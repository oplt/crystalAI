"""Deterministic replay identity and write-before-publish frame transport."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5


def replay_event_id(run: str, station: str, epoch: int, sequence: int, product: str) -> str:
    key = json.dumps([run, station, epoch, sequence, product], separators=(",", ":"))
    return str(uuid5(NAMESPACE_URL, key))


def publish_frame(root: Path, identity: str, frame: bytes, metadata: dict) -> None:
    root.mkdir(parents=True, exist_ok=True)
    record = {
        **metadata,
        "sequence_id": identity,
        "frame_sha256": hashlib.sha256(frame).hexdigest(),
    }
    for suffix, data in (("frame", frame), ("json", json.dumps(record, sort_keys=True).encode())):
        target = root / f"{identity}.{suffix}"
        if target.exists():
            if target.read_bytes() != data:
                raise ValueError("Replay identity already has different content")
            continue
        temporary = root / f".{identity}.{suffix}.tmp"
        with temporary.open("xb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        temporary.replace(target)


async def run_scenario(scenario: dict, dispatch, *, clock, sleep) -> list[dict]:
    """Run ordered logical events with an injected monotonic clock and scheduler.

    Outcome labels belong to the caller's oracle and never enter inference payloads.
    """
    if scenario.get("schema_version") != 1:
        raise ValueError("Unsupported replay scenario version")
    if not scenario.get("scenario_id") or not 0 < scenario.get("max_result_wait_seconds", 0) <= 300:
        raise ValueError("Scenario identity and bounded result wait are required")
    events = scenario.get("events", [])
    if not events or len(events) > 10000:
        raise ValueError("Scenario must contain 1-10000 events")
    previous = -1
    for event in events:
        offset = event.get("offset_ms")
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < previous:
            raise ValueError("Scenario offsets must be ordered nonnegative integers")
        previous = offset
    started = clock()
    trace = []
    for event in events:
        await sleep(max(0, started + event["offset_ms"] / 1000 - clock()))
        outcome = await dispatch(event)
        trace.append({"scenario_id": scenario["scenario_id"], **event, "outcome": outcome})
    return trace


def load_checked_frame(root: Path, relative: str, checksum: str, max_bytes: int) -> bytes:
    if Path(relative).is_absolute() or ".." in Path(relative).parts:
        raise ValueError("Replay frame must be relative")
    root = root.resolve()
    path = root / relative
    if any(part.is_symlink() for part in (path, *path.parents) if part != root):
        raise ValueError("Replay frame symlinks are forbidden")
    if not path.resolve().is_relative_to(root):
        raise ValueError("Replay frame escapes root")
    with path.open("rb") as stream:
        content = stream.read(max_bytes + 1)
    if not content or len(content) > max_bytes:
        raise ValueError("Invalid replay frame size")
    if hashlib.sha256(content).hexdigest() != checksum:
        raise ValueError("Replay checksum mismatch")
    return content
