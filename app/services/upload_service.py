"""Secure multi-file upload handling with extension, size, and magic-byte MIME validation."""

import hashlib
import os
import uuid
from pathlib import Path

from werkzeug.datastructures import FileStorage
from werkzeug.utils import secure_filename

# Magic-byte signatures for supported document formats
MAGIC_SIGNATURES: dict[str, tuple[bytes, ...]] = {
    "pdf": (b"%PDF-",),
    "jpg": (b"\xff\xd8\xff",),
    "jpeg": (b"\xff\xd8\xff",),
    "png": (b"\x89PNG\r\n\x1a\n",),
}

EXPECTED_MIME_BY_EXT: dict[str, str] = {
    "pdf": "application/pdf",
    "jpg": "image/jpeg",
    "jpeg": "image/jpeg",
    "png": "image/png",
}


class UploadValidationError(ValueError):
    """Raised when an uploaded file fails security, format, or size checks."""


def detect_mime_from_bytes(header_bytes: bytes, ext: str) -> str | None:
    """Inspect leading magic bytes to confirm actual file type independent of client headers."""
    signatures = MAGIC_SIGNATURES.get(ext)
    if not signatures:
        return None
    for sig in signatures:
        if header_bytes.startswith(sig):
            return EXPECTED_MIME_BY_EXT[ext]
    return None


def validate_and_store_upload(
    file_storage: FileStorage,
    upload_root: str,
    application_id: int,
    allowed_formats_csv: str,
    max_size_mb: int,
) -> dict:
    """Validate an uploaded file (extension, non-empty, size, magic bytes) and save it safely.

    Returns metadata dictionary suitable for creating an `UploadedDocument` record.
    """
    if not file_storage or not file_storage.filename:
        raise UploadValidationError("No file selected for upload.")

    original_name = secure_filename(file_storage.filename)
    if not original_name or "." not in original_name:
        raise UploadValidationError("Uploaded file must have a valid filename and extension.")

    ext = original_name.rsplit(".", 1)[1].lower()
    allowed_exts = {fmt.strip().lower() for fmt in allowed_formats_csv.split(",") if fmt.strip()}
    if ext not in allowed_exts:
        allowed_display = ", ".join(sorted(e.upper() for e in allowed_exts))
        raise UploadValidationError(
            f"Invalid file format '.{ext.upper()}'. Allowed formats for this document: {allowed_display}."
        )

    raw_bytes = file_storage.read()
    file_storage.seek(0)
    size_bytes = len(raw_bytes)

    if size_bytes == 0:
        raise UploadValidationError("Uploaded file is empty (0 bytes).")

    max_bytes = max_size_mb * 1024 * 1024
    if size_bytes > max_bytes:
        size_mb = size_bytes / (1024 * 1024)
        raise UploadValidationError(
            f"File size ({size_mb:.2f} MB) exceeds the maximum allowed limit of {max_size_mb} MB."
        )

    detected_mime = detect_mime_from_bytes(raw_bytes[:16], ext)
    if not detected_mime:
        raise UploadValidationError(
            f"File content does not match a valid {ext.upper()} signature. Corrupted or spoofed files are rejected."
        )

    sha256_hash = hashlib.sha256(raw_bytes).hexdigest()
    stored_filename = f"{uuid.uuid4().hex}.{ext}"

    app_dir = Path(upload_root) / f"app_{application_id}"
    app_dir.mkdir(parents=True, exist_ok=True)
    target_path = (app_dir / stored_filename).resolve()

    # Guard against path traversal
    if Path(upload_root).resolve() not in target_path.parents:
        raise UploadValidationError("Invalid upload storage path.")

    with open(target_path, "wb") as handle:
        handle.write(raw_bytes)

    return {
        "original_filename": original_name,
        "stored_filename": stored_filename,
        "file_path": str(target_path),
        "mime_type": detected_mime,
        "file_extension": ext,
        "file_size_bytes": size_bytes,
        "sha256_hash": sha256_hash,
    }


def remove_stored_file(file_path: str) -> None:
    """Safely delete an uploaded file from disk if it exists."""
    try:
        if file_path and os.path.isfile(file_path):
            os.remove(file_path)
    except OSError:
        # File cleanup failure should not crash DB rollback/delete flows
        pass
