"""Bounded multipart upload reading for Crystal endpoints."""

from fastapi import HTTPException, UploadFile, status


async def read_bounded_upload(file: UploadFile, *, max_bytes: int, label: str) -> bytes:
    """Read at most the configured limit plus one byte before validation."""
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(min(1024 * 1024, max_bytes - total + 1))
        if not chunk:
            break
        chunks.append(chunk)
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"Uploaded {label} exceeds the maximum allowed size.",
            )
    return b"".join(chunks)
