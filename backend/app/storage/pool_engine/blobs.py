"""Content-addressed compressed blob store for large text/attachment cells (> 4 KB).

Keeps SQLite B-Tree leaf pages narrow and cache-friendly by externalizing large
text payloads into `data/blobs/<sha256[:2]>/<sha256>.blob`, compressed with
zstandard when available or stdlib zlib otherwise.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
import tempfile
from typing import Any, Callable, Iterable
import zlib

try:
    import zstandard as _zstd  # type: ignore[import-not-found]
except Exception:
    _zstd = None

BLOB_PREFIX = "\x00blob:"
_MAGIC_ZSTD = b"ZST1"
_MAGIC_ZLIB = b"ZLB1"


class BlobStore:
    """Thread-safe content-addressed blob store backed by a local directory."""

    def __init__(self, root_getter: Callable[[], Path], *, threshold_bytes: int = 4096) -> None:
        self._root_getter = root_getter
        self.threshold_bytes = max(256, int(threshold_bytes))

    @property
    def root(self) -> Path:
        return Path(self._root_getter())

    def _blob_path(self, digest: str) -> Path:
        return self.root / digest[:2] / f"{digest}.blob"

    @staticmethod
    def is_pointer(value: Any) -> bool:
        return isinstance(value, str) and value.startswith(BLOB_PREFIX)

    @staticmethod
    def parse_pointer(pointer: str) -> tuple[str, int]:
        body = pointer[len(BLOB_PREFIX):]
        digest, _, size_str = body.partition(":")
        try:
            raw_len = int(size_str) if size_str else 0
        except ValueError:
            raw_len = 0
        return digest, raw_len

    def encode_text(self, text: str) -> str:
        """Externalize `text` if its UTF-8 size exceeds `threshold_bytes`."""
        if not text or text.startswith(BLOB_PREFIX):
            return text
        raw = text.encode("utf-8")
        if len(raw) <= self.threshold_bytes:
            return text
        digest = hashlib.sha256(raw).hexdigest()
        dest = self._blob_path(digest)
        if not dest.is_file():
            dest.parent.mkdir(parents=True, exist_ok=True)
            if _zstd is not None:
                payload = _MAGIC_ZSTD + _zstd.ZstdCompressor(level=3).compress(raw)
            else:
                payload = _MAGIC_ZLIB + zlib.compress(raw, level=6)
            fd, tmp_name = tempfile.mkstemp(prefix=".tmp-", dir=str(dest.parent))
            try:
                with os.fdopen(fd, "wb") as fh:
                    fh.write(payload)
                os.replace(tmp_name, dest)
            except Exception:
                try:
                    os.unlink(tmp_name)
                except OSError:
                    pass
                raise
        return f"{BLOB_PREFIX}{digest}:{len(raw)}"

    def decode_text(self, value: Any) -> Any:
        """Inflate a blob pointer back to its original UTF-8 text."""
        if not self.is_pointer(value):
            return value
        digest, _ = self.parse_pointer(value)
        if len(digest) != 64:
            return value
        path = self._blob_path(digest)
        if not path.is_file():
            return ""
        data = path.read_bytes()
        magic, body = data[:4], data[4:]
        if magic == _MAGIC_ZSTD and _zstd is not None:
            raw = _zstd.ZstdDecompressor().decompress(body)
        elif magic == _MAGIC_ZLIB:
            raw = zlib.decompress(body)
        else:
            raw = data
        return raw.decode("utf-8", errors="replace")

    def stats(self) -> dict[str, int]:
        root = self.root
        if not root.is_dir():
            return {"count": 0, "disk_bytes": 0}
        count = 0
        total = 0
        for p in root.rglob("*.blob"):
            if p.is_file():
                count += 1
                total += p.stat().st_size
        return {"count": count, "disk_bytes": total}

    def gc(self, referenced_digests: Iterable[str]) -> int:
        """Delete unreferenced `.blob` files; returns number of reclaimed files."""
        keep = set(referenced_digests)
        root = self.root
        if not root.is_dir():
            return 0
        removed = 0
        for p in list(root.rglob("*.blob")):
            if p.stem not in keep:
                try:
                    p.unlink()
                    removed += 1
                except OSError:
                    pass
        return removed
