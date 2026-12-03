"""Evidence files (voice clips, receipt photos) on local disk, addressed by content hash.

Files are written once and never changed. Swap this module for object storage later;
callers only use save() and path().
"""
import hashlib
import os
from pathlib import Path

DEFAULT_ROOT = Path(__file__).resolve().parents[2] / "storage"
EXTENSIONS = {
    "audio/webm": ".webm", "audio/ogg": ".ogg", "audio/mp4": ".m4a", "audio/mpeg": ".mp3", "audio/wav": ".wav",
    "audio/x-wav": ".wav", "audio/aac": ".aac", "audio/x-m4a": ".m4a",
    "image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif",
}
MAX_BYTES = 20 * 1024 * 1024


class StorageError(ValueError):
    pass


def root() -> Path:
    return Path(os.environ.get("HISAB_STORAGE") or DEFAULT_ROOT)


def clean_mime(mime: str | None) -> str:
    """'audio/webm;codecs=opus' -> 'audio/webm'."""
    return (mime or "").split(";")[0].strip().lower()


def save(org_id, data: bytes, mime: str | None) -> dict:
    """Store one file. Returns {file_path, sha256, mime, bytes}; file_path is relative to the root."""
    mime = clean_mime(mime)
    if mime not in EXTENSIONS:
        raise StorageError(f"unsupported file type {mime or 'unknown'}")
    if not data:
        raise StorageError("the file is empty")
    if len(data) > MAX_BYTES:
        raise StorageError("the file is larger than 20 MB")
    sha = hashlib.sha256(data).hexdigest()
    rel = Path(str(org_id)) / sha[:2] / (sha + EXTENSIONS[mime])
    full = root() / rel
    if not full.exists():
        full.parent.mkdir(parents=True, exist_ok=True)
        tmp = full.with_suffix(full.suffix + ".part")
        tmp.write_bytes(data)
        tmp.replace(full)
    return {"file_path": rel.as_posix(), "sha256": sha, "mime": mime, "bytes": len(data)}


def path(file_path: str) -> Path:
    """Absolute path of a stored file; refuses anything outside the storage root."""
    base = root().resolve()
    full = (base / file_path).resolve()
    if base not in full.parents or not full.is_file():
        raise StorageError("file not found")
    return full


def read(file_path: str) -> bytes:
    return path(file_path).read_bytes()
