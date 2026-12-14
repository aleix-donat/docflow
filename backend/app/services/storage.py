"""Local filesystem storage for uploaded documents.

Files are stored under server-generated keys (``<org_id>/<uuid>.pdf``); the
client-supplied filename is never used to build a path. Every resolved path is
checked to stay inside the storage root as defence in depth against traversal.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
import unicodedata
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

CHUNK = 64 * 1024


class StorageError(Exception):
    pass


class UploadTooLarge(StorageError):
    pass


@dataclass
class StagedFile:
    path: Path
    size: int
    sha256: str
    head: bytes


def safe_display_filename(name: str | None, max_len: int = 200) -> str:
    """Return a harmless display name. Used only for display, never for paths."""
    name = unicodedata.normalize("NFKC", name or "")
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r"[\x00-\x1f\x7f<>:\"|?*]", "_", name).strip(" .")
    if not name:
        name = "document.pdf"
    if len(name) > max_len:
        stem, dot, ext = name.rpartition(".")
        name = (stem[: max_len - len(ext) - 1] + dot + ext) if dot and len(ext) <= 10 else name[:max_len]
    return name


class LocalStorage:
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._staging = self.root / ".staging"
        self._staging.mkdir(exist_ok=True)

    def _resolve(self, key: str) -> Path:
        if not re.fullmatch(r"[0-9a-f-]{36}/[0-9a-f]{32}\.pdf", key):
            raise StorageError("invalid storage key")
        path = (self.root / key).resolve()
        if not path.is_relative_to(self.root):
            raise StorageError("storage key escapes root")
        return path

    def stage(self, src: BinaryIO, max_bytes: int) -> StagedFile:
        """Stream an upload to a staging file, enforcing the size limit and hashing as we go."""
        digest = hashlib.sha256()
        size = 0
        head = b""
        fd, tmp_name = tempfile.mkstemp(dir=self._staging, suffix=".part")
        tmp = Path(tmp_name)
        try:
            with os.fdopen(fd, "wb") as out:
                while True:
                    chunk = src.read(CHUNK)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > max_bytes:
                        raise UploadTooLarge(f"File exceeds the {max_bytes} byte limit")
                    if len(head) < 1024:
                        head += chunk[: 1024 - len(head)]
                    digest.update(chunk)
                    out.write(chunk)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        return StagedFile(path=tmp, size=size, sha256=digest.hexdigest(), head=head)

    def commit(self, staged: StagedFile, org_id: uuid.UUID) -> str:
        key = f"{org_id}/{uuid.uuid4().hex}.pdf"
        dest = self._resolve(key)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(staged.path), dest)
        return key

    def discard(self, staged: StagedFile) -> None:
        staged.path.unlink(missing_ok=True)

    def path_for(self, key: str) -> Path:
        path = self._resolve(key)
        if not path.is_file():
            raise StorageError("stored file not found")
        return path

    def delete(self, key: str) -> None:
        self._resolve(key).unlink(missing_ok=True)
