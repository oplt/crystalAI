"""Confined, bounded extraction and decoding for native dataset uploads."""

import io
import stat
import zipfile
from pathlib import Path

MAX_IMPORT_FILES = 10000
MAX_IMAGE_BYTES = 16 * 1024 * 1024
MAX_IMAGE_PIXELS = 16_000_000


def extract_archive(content: bytes, root: Path, *, max_bytes: int) -> None:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        members = archive.infolist()
        if not members or len(members) > MAX_IMPORT_FILES:
            raise ValueError("Import archive has too many entries or is empty.")
        total = 0
        seen: set[str] = set()
        for member in members:
            name = member.filename
            path = Path(name)
            mode = stat.S_IFMT(member.external_attr >> 16)
            if (
                path.is_absolute()
                or ".." in path.parts
                or "\\" in name
                or ":" in name
                or name in seen
                or mode not in {0, stat.S_IFREG, stat.S_IFDIR}
                or member.flag_bits & 1
            ):
                raise ValueError("Unsafe or duplicate archive member.")
            seen.add(name)
            total += member.file_size
            if (
                total > max_bytes
                or member.file_size > MAX_IMAGE_BYTES
                or member.file_size > max(1, member.compress_size) * 100
            ):
                raise ValueError("Archive exceeds import expansion limits.")
            target = root / path
            if not target.resolve().is_relative_to(root.resolve()):
                raise ValueError("Archive path escapes import directory.")
            if member.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with archive.open(member) as stream, target.open("xb") as output:
                data = stream.read(MAX_IMAGE_BYTES + 1)
                if len(data) != member.file_size or len(data) > MAX_IMAGE_BYTES:
                    raise ValueError("Invalid archive member size.")
                output.write(data)


def image_dimensions(content: bytes) -> tuple[int, int, str]:
    # Pillow remains an optional import at the native-import boundary.
    from PIL import Image  # noqa: PLC0415

    try:
        with Image.open(
            io.BytesIO(content), formats=["PNG", "JPEG", "BMP", "WEBP", "TIFF"]
        ) as image:
            if not 0 < image.width * image.height <= MAX_IMAGE_PIXELS:
                raise ValueError("Image dimensions exceed the import limit.")
            size = image.size
            if image.format is None or image.format not in Image.MIME:
                raise ValueError("Unsupported image format.")
            content_type = Image.MIME[image.format]
            image.verify()
        with Image.open(io.BytesIO(content)) as image:
            image.load()
        return size[0], size[1], content_type
    except (OSError, Image.DecompressionBombError) as exc:
        raise ValueError("Invalid or oversized image.") from exc
