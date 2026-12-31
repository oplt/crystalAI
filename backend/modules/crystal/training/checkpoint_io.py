"""Portable checkpoint checks shared by local and exported training runners."""

import hashlib
import os
import shutil
import subprocess
from pathlib import Path

MAX_CHECKPOINT_BYTES = 512 * 1024 * 1024


def validate_partitions(manifest: dict) -> None:
    groups, contents = {}, {}
    for item in manifest.get("items", []):
        split = item.get("split")
        if split not in {"train", "validation", "test"}:
            raise ValueError("Every sample requires a valid partition.")
        held_out = (
            item.get("held_out_benchmark")
            or item.get("split_provenance") == "source_test_holdout"
            or item.get("metadata", {}).get("source_split") == "test"
        )
        if held_out and split != "test":
            raise ValueError("Held-out test images cannot enter training or calibration.")
        digest = item.get("checksum")
        group = item.get("sequence_key") or digest
        if not digest or not group:
            raise ValueError("Every sample requires a checksummed source group.")
        if groups.setdefault(group, split) != split or contents.setdefault(digest, split) != split:
            raise ValueError("Dataset groups or image content leak across partitions.")


def source_bytes(config: dict, download, max_bytes: int) -> bytes | None:
    if config.get("init_mode", "base") == "base":
        return None
    if config.get("init_mode") != "finetune":
        raise ValueError("Only base training and fine-tuning are supported.")
    key, checksum = config.get("source_checkpoint_key"), config.get("source_checkpoint_checksum")
    if not key or not checksum:
        raise ValueError("Fine-tuning requires a source checkpoint key and checksum.")
    content = download(key)
    if not 0 < len(content) <= max_bytes:
        raise ValueError("Source checkpoint is empty or exceeds the input byte limit.")
    if hashlib.sha256(content).hexdigest() != checksum:
        raise ValueError("Source checkpoint checksum mismatch.")
    return content


def source_checkpoint(
    config: dict, package_root: Path, override: Path | None = None
) -> Path | None:
    mode = config.get("init_mode", "base")
    if mode == "resume":
        raise ValueError("Optimizer/scheduler resume is not yet supported.")
    if mode == "base":
        return None
    if mode != "finetune":
        raise ValueError("Unsupported checkpoint initialization mode.")
    configured = os.environ.get("CRYSTAL_SOURCE_CHECKPOINT")
    path = override or (
        Path(configured) if configured else package_root / "weights/source_checkpoint.pt"
    )
    if (
        path.is_symlink()
        or not path.is_file()
        or not 0 < path.stat().st_size <= MAX_CHECKPOINT_BYTES
    ):
        raise ValueError("Source checkpoint is missing, empty, unsafe or oversized.")
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != config.get("source_checkpoint_checksum"):
        raise ValueError("Source checkpoint checksum mismatch.")
    if (
        str(config.get("base_model", "")).endswith(".pt")
        and os.environ.get("CRYSTAL_CHECKPOINT_SANDBOX") != "1"
    ):
        raise RuntimeError("YOLO checkpoint loading requires filesystem/network sandbox isolation.")
    return path


def sandbox_command(
    command: list[str], root: Path, output: Path, environment: dict, readonly=()
) -> list[str]:
    executable = shutil.which("bwrap")
    if executable is None:
        raise RuntimeError("YOLO checkpoint fine-tuning requires bubblewrap isolation.")
    output.mkdir(parents=True, exist_ok=True)
    args = [
        executable,
        "--unshare-all",
        "--die-with-parent",
        "--new-session",
        "--cap-drop",
        "ALL",
        "--clearenv",
        "--proc",
        "/proc",
        "--dev",
        "/dev",
    ]
    paths = {Path(path) for path in ("/usr", "/lib", "/lib64", "/bin", "/etc/ld.so.cache")}
    paths.update(
        {Path(command[0]).absolute().parent.parent, Path(command[0]).resolve().parent.parent}
    )
    paths.update(Path(path) for path in readonly)
    for path in sorted(paths):
        if path != Path("/") and path.exists():
            args.extend(["--ro-bind", str(path), str(path)])
    args.extend(
        [
            "--bind",
            str(root.resolve()),
            str(root.resolve()),
            "--bind",
            str(output.resolve()),
            str(output.resolve()),
        ]
    )
    if environment.get("CRYSTAL_TRAINING_DEVICE", "cpu").startswith("cuda"):
        args.extend(["--ro-bind", "/sys", "/sys"])
        for path in sorted(Path("/dev").glob("nvidia*")):
            args.extend(["--dev-bind", str(path), str(path)])
        if Path("/dev/dri").exists():
            args.extend(["--dev-bind", "/dev/dri", "/dev/dri"])
    allowed = {
        "PATH",
        "OMP_NUM_THREADS",
        "MKL_NUM_THREADS",
        "OPENBLAS_NUM_THREADS",
        "TORCH_NUM_THREADS",
        "CRYSTAL_SOURCE_CHECKPOINT",
        "CRYSTAL_TRAINING_MAX_MEMORY_BYTES",
        "PYTHONHASHSEED",
    }
    for key in sorted(allowed.intersection(environment)):
        args.extend(["--setenv", key, str(environment[key])])
    args.extend(
        [
            "--setenv",
            "HOME",
            str(output.resolve()),
            "--setenv",
            "CRYSTAL_CHECKPOINT_SANDBOX",
            "1",
            "--chdir",
            str(root.resolve()),
            "--",
            *command,
        ]
    )
    return args


def run_in_sandbox(config: dict, root: Path, output: Path, command: list[str]) -> bool:
    if config.get("init_mode") != "finetune" or os.environ.get("CRYSTAL_CHECKPOINT_SANDBOX") == "1":
        return False
    environment = {**os.environ, "CRYSTAL_TRAINING_DEVICE": config.get("device", "cpu")}
    readonly = []
    if "--weights" in command:
        readonly.append(Path(command[command.index("--weights") + 1]).resolve())
    args = sandbox_command(command, root, output, environment, readonly=readonly)
    subprocess.run(args, check=True, env={"PATH": environment.get("PATH", "/usr/bin:/bin")})  # noqa: S603 - verified runner
    return True


def load_state(model, path: Path, *, replace_classifier_head: bool = False) -> dict:
    import torch  # noqa: PLC0415 - optional training dependency

    state = torch.load(path, map_location="cpu", weights_only=True)
    expected = model.state_dict()
    if not isinstance(state, dict) or set(state) != set(expected):
        raise ValueError("Source checkpoint parameter keys do not match the architecture.")
    if any(
        not isinstance(tensor, torch.Tensor) or not torch.isfinite(tensor).all()
        for tensor in state.values()
    ):
        raise ValueError("Source checkpoint parameters must be finite tensors.")
    head_keys = {"10.weight", "10.bias"} if replace_classifier_head else set()
    replace_head = (
        replace_classifier_head and state["10.weight"].shape != expected["10.weight"].shape
    )
    adapted = dict(state)
    for key, tensor in state.items():
        if tensor.shape == expected[key].shape:
            continue
        if not replace_head or key not in head_keys or tensor.shape[1:] != expected[key].shape[1:]:
            raise ValueError(f"Source checkpoint parameter shape mismatch: {key}")
        adapted[key] = expected[key]
    if replace_head:
        if state["10.weight"].shape[0] != state["10.bias"].numel():
            raise ValueError("Source classifier weight and bias shapes disagree.")
        for key in head_keys:
            adapted[key] = expected[key]
    model.load_state_dict(adapted, strict=True)
    return adapted
