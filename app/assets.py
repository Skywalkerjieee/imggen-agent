from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass
from pathlib import Path

_ASSET_REFERENCE = re.compile(r"^/assets/(inputs|outputs)/([0-9a-f]{32})$")
_IMAGE_FORMATS = {
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/webp": ".webp",
    "image/gif": ".gif",
}


@dataclass(frozen=True, slots=True)
class StoredAsset:
    asset_id: str
    bucket: str
    reference: str
    content_type: str
    path: Path
    size: int


@dataclass(frozen=True, slots=True)
class StoredFileAsset:
    asset_id: str
    reference: str
    filename: str
    content_type: str
    path: Path
    size: int


class AssetStore:
    """Store image assets below an opaque, per-user filesystem namespace."""

    buckets = frozenset({"inputs", "outputs"})

    def __init__(self, root: Path, max_bytes: int = 20 * 1024 * 1024) -> None:
        self.root = root.resolve()
        self.max_bytes = max_bytes

    @staticmethod
    def parse_reference(reference: str) -> tuple[str, str] | None:
        match = _ASSET_REFERENCE.fullmatch(reference)
        return (match.group(1), match.group(2)) if match else None

    @classmethod
    def is_reference(cls, reference: str) -> bool:
        return cls.parse_reference(reference) is not None

    @staticmethod
    def _owner_directory(user_id: str) -> str:
        if not isinstance(user_id, str) or not user_id.strip():
            raise ValueError("A non-empty user_id is required for asset operations")
        return hashlib.sha256(user_id.encode("utf-8")).hexdigest()

    @staticmethod
    def detect_image(data: bytes) -> tuple[str, str]:
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png", ".png"
        if data.startswith(b"\xff\xd8\xff"):
            return "image/jpeg", ".jpg"
        if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return "image/webp", ".webp"
        if data.startswith((b"GIF87a", b"GIF89a")):
            return "image/gif", ".gif"
        raise ValueError("Only PNG, JPEG, WEBP, and GIF image assets are supported")

    def save(self, user_id: str, data: bytes, *, bucket: str = "inputs") -> StoredAsset:
        owner = self._owner_directory(user_id)
        if bucket not in self.buckets:
            raise ValueError("Invalid asset bucket")
        if not data:
            raise ValueError("Image asset must not be empty")
        if len(data) > self.max_bytes:
            raise ValueError(f"Image asset exceeds the {self.max_bytes}-byte limit")
        content_type, suffix = self.detect_image(data)
        asset_id = uuid.uuid4().hex
        directory = self.root / owner / bucket
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{asset_id}{suffix}"
        with path.open("xb") as image_file:
            image_file.write(data)
        return StoredAsset(
            asset_id=asset_id,
            bucket=bucket,
            reference=f"/assets/{bucket}/{asset_id}",
            content_type=content_type,
            path=path,
            size=len(data),
        )

    def resolve(self, user_id: str, reference: str) -> StoredAsset:
        owner = self._owner_directory(user_id)
        parsed = self.parse_reference(reference)
        if parsed is None:
            raise FileNotFoundError("Asset not found")
        bucket, asset_id = parsed
        directory = (self.root / owner / bucket).resolve()
        for content_type, suffix in _IMAGE_FORMATS.items():
            path = directory / f"{asset_id}{suffix}"
            if not path.is_file():
                continue
            resolved_path = path.resolve()
            if resolved_path.parent != directory:
                raise FileNotFoundError("Asset not found")
            return StoredAsset(
                asset_id=asset_id,
                bucket=bucket,
                reference=reference,
                content_type=content_type,
                path=resolved_path,
                size=resolved_path.stat().st_size,
            )
        raise FileNotFoundError("Asset not found")

    def read(self, user_id: str, reference: str) -> tuple[bytes, str]:
        asset = self.resolve(user_id, reference)
        if asset.size > self.max_bytes:
            raise ValueError("Stored image asset exceeds the configured size limit")
        return asset.path.read_bytes(), asset.content_type


class FileAssetStore:
    """Store opaque downloadable files in a per-owner namespace."""

    _reference = re.compile(r"^/files/([0-9a-f]{32})$")

    def __init__(self, root: Path, max_bytes: int = 20 * 1024 * 1024) -> None:
        self.root = root.resolve()
        self.max_bytes = max_bytes

    @staticmethod
    def _safe_filename(filename: str) -> str:
        if not isinstance(filename, str):
            raise ValueError("A filename is required")  # noqa: TRY004 - API input validation
        name = filename.replace(chr(92), chr(47)).rsplit(chr(47), 1)[-1]
        name = "".join(char for char in name if char >= " " and char != "\x7f")
        name = name.strip(" .")[:255]
        if name in {"", ".", ".."}:
            raise ValueError("A valid filename is required")
        return name

    @classmethod
    def is_reference(cls, reference: str) -> bool:
        return isinstance(reference, str) and cls._reference.fullmatch(reference) is not None

    def save(self, user_id: str, data: bytes, filename: str) -> StoredFileAsset:
        owner = AssetStore._owner_directory(user_id)
        safe_name = self._safe_filename(filename)
        if not data:
            raise ValueError("File asset must not be empty")
        if len(data) > self.max_bytes:
            raise ValueError(f"File asset exceeds the {self.max_bytes}-byte limit")

        asset_id = uuid.uuid4().hex
        directory = self.root / owner / "files"
        directory.mkdir(parents=True, exist_ok=True)
        asset_directory = directory / asset_id
        asset_directory.mkdir()
        path = asset_directory / "content.bin"
        metadata_path = asset_directory / "metadata.json"
        try:
            with path.open("xb") as file_handle:
                file_handle.write(data)
            with metadata_path.open("x", encoding="utf-8") as metadata_handle:
                json.dump({"filename": safe_name}, metadata_handle, ensure_ascii=False)
        except OSError:
            path.unlink(missing_ok=True)
            metadata_path.unlink(missing_ok=True)
            asset_directory.rmdir()
            raise
        return StoredFileAsset(
            asset_id=asset_id,
            reference=f"/files/{asset_id}",
            filename=safe_name,
            content_type="application/octet-stream",
            path=path,
            size=len(data),
        )

    def resolve(self, user_id: str, reference: str) -> StoredFileAsset:
        owner = AssetStore._owner_directory(user_id)
        match = self._reference.fullmatch(reference) if isinstance(reference, str) else None
        if match is None:
            raise FileNotFoundError("File asset not found")
        asset_id = match.group(1)
        owner_directory = (self.root / owner / "files").resolve()
        directory = (owner_directory / asset_id).resolve()
        if directory.parent != owner_directory:
            raise FileNotFoundError("File asset not found")
        path = directory / "content.bin"
        metadata_path = directory / "metadata.json"
        if not path.is_file() or not metadata_path.is_file():
            raise FileNotFoundError("File asset not found")
        resolved_path = path.resolve()
        if resolved_path.parent != directory:
            raise FileNotFoundError("File asset not found")
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            filename = self._safe_filename(metadata["filename"])
        except (OSError, KeyError, TypeError, ValueError, json.JSONDecodeError):
            raise FileNotFoundError("File asset not found") from None
        return StoredFileAsset(
            asset_id=asset_id,
            reference=reference,
            filename=filename,
            content_type="application/octet-stream",
            path=resolved_path,
            size=resolved_path.stat().st_size,
        )

    def read(self, user_id: str, reference: str) -> tuple[bytes, str]:
        asset = self.resolve(user_id, reference)
        if asset.size > self.max_bytes:
            raise ValueError("Stored file asset exceeds the configured size limit")
        return asset.path.read_bytes(), asset.content_type
