"""Task-aware export of immutable managed snapshots, including anomaly masks."""

import asyncio
import hashlib
import json
import tempfile
import zipfile
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from backend.core.config import settings
from backend.core.storage import ObjectStorage
from backend.modules.crystal.datasets.models import CrystalDatasetVersion
from backend.modules.crystal.permissions import authorize_crystal_operator
from backend.modules.crystal.repository import workspace_get


def _load_local(key: str) -> bytes:
    root = Path(settings.STORAGE_LOCAL_ROOT).resolve()
    path = (root / key).resolve()
    if not path.is_relative_to(root):
        raise ValueError("Invalid dataset storage key.")
    return path.read_bytes()


async def _load_verified(key: str, checksum: str) -> bytes:
    storage = ObjectStorage()
    if storage.is_configured:
        content = await storage.download_bytes(key)
    else:
        content = await asyncio.to_thread(_load_local, key)
    if hashlib.sha256(content).hexdigest() != checksum:
        raise ValueError("Dataset object checksum mismatch.")
    return content


async def export_version(db: AsyncSession, *, user_id: str, version_id: str) -> bytes:
    await authorize_crystal_operator(db, user_id)
    entity = await workspace_get(db, CrystalDatasetVersion, version_id)
    if entity is None:
        raise HTTPException(status_code=404, detail="Dataset version not found.")
    if entity.status != "published":
        raise HTTPException(status_code=409, detail="Only published snapshots can be exported.")
    manifest_bytes = json.dumps(
        entity.manifest_json, sort_keys=True, separators=(",", ":")
    ).encode()
    if hashlib.sha256(manifest_bytes).hexdigest() != entity.checksum:
        raise HTTPException(status_code=409, detail="Dataset snapshot checksum mismatch.")
    with tempfile.SpooledTemporaryFile(max_size=8 * 1024 * 1024) as output:
        with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("manifest.json", manifest_bytes)
            total = len(manifest_bytes)
            index_entries: dict[str, str] = {}
            for index, item in enumerate(entity.manifest_json["items"]):
                content = await _load_verified(item["storage_key"], item["checksum"])
                total += len(content)
                if total > settings.STORAGE_MAX_OBJECT_BYTES:
                    raise HTTPException(
                        status_code=413, detail="Dataset export exceeds byte limit."
                    )
                name = f"images/{index}{Path(item.get('filename', item['storage_key'])).suffix}"
                archive.writestr(name, content)
                index_entries[item["storage_key"]] = name
                for annotation in item["annotations"]:
                    mask = annotation.get("mask")
                    if not isinstance(mask, dict):
                        continue
                    content = await _load_verified(mask["storage_key"], mask["checksum"])
                    total += len(content)
                    if total > settings.STORAGE_MAX_OBJECT_BYTES:
                        raise HTTPException(
                            status_code=413, detail="Dataset export exceeds byte limit."
                        )
                    name = f"masks/{index}{Path(mask['storage_key']).suffix}"
                    archive.writestr(name, content)
                    index_entries[mask["storage_key"]] = name
            archive.writestr("archive-index.json", json.dumps(index_entries, sort_keys=True))
        if output.tell() > settings.STORAGE_MAX_OBJECT_BYTES:
            raise HTTPException(status_code=413, detail="Dataset export exceeds byte limit.")
        output.seek(0)
        return output.read(settings.STORAGE_MAX_OBJECT_BYTES)
