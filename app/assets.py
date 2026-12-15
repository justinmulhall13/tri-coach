"""The page shell and static text files, compressed once and revalidated cheaply.

The whole app is one HTML file of about 370 KB. Sending it uncompressed, or
compressing it again for every launch, is the slowest part of a warm start. Each
file is therefore read once, hashed, and compressed once per version of the
file; after that a launch costs either a ready-made body or, when the browser
already has this version, a 304 with no body at all.

The ETag is a hash of the bytes, so it survives a redeploy that did not change
the file. gzip is always available. Brotli is used when the `brotli` package is
installed and is prepared off the request path, because its best setting is too
slow to run while someone waits.

The image build goes one step further and does the compressing ahead of time
(`python -m app.assets static/index.html static/sw.js`). The results are kept
beside the app, named by content hash, and a machine that has just started
serves them from its first request without spending any CPU on compression. A
file that changed since the build has a different hash, so an old copy can never
be sent for it.
"""
from __future__ import annotations

import gzip
import hashlib
import mimetypes
import os
import sys
import threading
from pathlib import Path
from typing import Any, Mapping

from starlette.responses import Response

try:  # optional: gzip alone is a complete answer
    import brotli as _brotli
except Exception:  # noqa: BLE001 - not installed, or not loadable on this platform
    _brotli = None

# Text that compresses well. Images and fonts are already compressed.
COMPRESSIBLE = frozenset({
    ".html", ".js", ".mjs", ".css", ".json", ".svg", ".txt", ".map", ".xml",
    ".webmanifest",
})
# Below this a compressed body is no smaller once its header is counted.
MIN_COMPRESS_BYTES = 1024
# A file larger than this is not held in memory; it is streamed from disk.
MAX_CACHED_BYTES = 4 * 1024 * 1024

# The shell changes on every deploy, so the browser must ask each time; with an
# ETag the answer to "has it changed?" is a 304 and costs almost nothing.
REVALIDATE = "no-cache"
# A URL carrying a version (`?v=...`) names one exact file for ever.
IMMUTABLE = "public, max-age=31536000, immutable"
# Icons and other images change rarely and have no version in their URL.
RARELY_CHANGES = "public, max-age=604800, stale-while-revalidate=2592000"
IMAGE_SUFFIXES = frozenset({
    ".png", ".jpg", ".jpeg", ".webp", ".avif", ".gif", ".ico", ".woff", ".woff2",
})

# Where bodies compressed at build time are kept. `ASSET_CACHE_DIR` moves it.
PRECOMPRESSED_DIR = Path(os.environ.get("ASSET_CACHE_DIR")
                         or Path(__file__).resolve().parent.parent / ".asset-cache")


class Asset:
    """One version of one file: its bytes, its hash, and its compressed forms."""

    def __init__(self, path: Path, raw: bytes, stamp: tuple[int, int]) -> None:
        self.path = path
        self.raw = raw
        self.stamp = stamp
        self.version = hashlib.sha256(raw).hexdigest()[:16]
        self.media_type = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
        self.compressible = (path.suffix.lower() in COMPRESSIBLE
                             and len(raw) >= MIN_COMPRESS_BYTES)
        self._gz: bytes | None = None
        self._br: bytes | None = None
        self._br_started = False
        self._br_looked = False
        self._lock = threading.Lock()

    def sidecar(self, extension: str) -> Path:
        """Where this exact version's build-time body lives (`gz` or `br`)."""
        return PRECOMPRESSED_DIR / f"{self.path.name}.{self.version}.{extension}"

    def _prebuilt(self, extension: str) -> bytes | None:
        try:
            body = self.sidecar(extension).read_bytes()
        except OSError:
            return None
        return body or None

    def gzip(self) -> bytes:
        with self._lock:
            if self._gz is None:
                # mtime=0 keeps the output identical from one process to the next.
                self._gz = (self._prebuilt("gz")
                            or gzip.compress(self.raw, compresslevel=9, mtime=0))
            return self._gz

    def brotli(self, *, wait: bool = False) -> bytes | None:
        """The Brotli body if it is ready. `wait=True` builds it now.

        A body made at build time needs no `brotli` package to be served.
        """
        if self._br is None and not self._br_looked:
            with self._lock:
                if self._br is None and not self._br_looked:
                    self._br = self._prebuilt("br")
                    self._br_looked = True
        if self._br is None and wait and _brotli is not None:
            body = _brotli.compress(self.raw, quality=11)
            with self._lock:
                self._br = body
        return self._br

    def brotli_soon(self) -> None:
        """Start building the Brotli body in the background, once."""
        if _brotli is None or self._br is not None or self._br_started:
            return
        self._br_started = True
        threading.Thread(target=lambda: self.brotli(wait=True), daemon=True,
                         name="asset-brotli").start()

    def etag(self, encoding: str | None) -> str:
        suffix = {"gzip": "-gz", "br": "-br"}.get(encoding or "", "")
        return f'"{self.version}{suffix}"'

    def matches(self, if_none_match: str | None) -> bool:
        if not if_none_match:
            return False
        if if_none_match.strip() == "*":
            return True
        for tag in if_none_match.split(","):
            tag = tag.strip().removeprefix("W/").strip('"')
            if tag in (self.version, f"{self.version}-gz", f"{self.version}-br"):
                return True
        return False


_assets: dict[str, Asset] = {}
_assets_lock = threading.Lock()


def load(path: str | os.PathLike[str]) -> Asset:
    """The current version of `path`, read again only when the file changed."""
    target = Path(path)
    stat = target.stat()
    stamp = (stat.st_mtime_ns, stat.st_size)
    key = str(target)
    with _assets_lock:
        held = _assets.get(key)
        if held is not None and held.stamp == stamp:
            return held
    asset = Asset(target, target.read_bytes(), stamp)
    with _assets_lock:
        _assets[key] = asset
    return asset


def version(path: str | os.PathLike[str]) -> str | None:
    """Content hash of `path`, or None when it cannot be read."""
    try:
        return load(path).version
    except OSError:
        return None


def _accepts(header: str | None, name: str) -> bool:
    for token in (header or "").split(","):
        coding, _, params = token.strip().partition(";")
        if coding.strip().lower() != name:
            continue
        quality = params.strip().lower().replace(" ", "")
        return quality not in {"q=0", "q=0.0", "q=0.00", "q=0.000"}
    return False


def _choose(asset: Asset, accept_encoding: str | None) -> tuple[bytes, str | None]:
    if asset.compressible:
        if _accepts(accept_encoding, "br"):
            body = asset.brotli()
            if body is not None:
                return body, "br"
            asset.brotli_soon()      # this request gets gzip; the next gets Brotli
        if _accepts(accept_encoding, "gzip"):
            return asset.gzip(), "gzip"
    return asset.raw, None


def response(path: str | os.PathLike[str], request_headers: Mapping[str, str], *,
             cache_control: str = REVALIDATE,
             extra_headers: Mapping[str, str] | None = None,
             media_type: str | None = None) -> Response:
    """Serve `path` from memory: 304 when the browser has this version, else the body."""
    asset = load(path)
    body, encoding = _choose(asset, request_headers.get("accept-encoding"))
    headers: dict[str, str] = {
        "ETag": asset.etag(encoding),
        "Cache-Control": cache_control,
        "X-Asset-Version": asset.version,
    }
    if asset.compressible:
        headers["Vary"] = "Accept-Encoding"
    if extra_headers:
        headers.update(extra_headers)
    if asset.matches(request_headers.get("if-none-match")):
        return Response(status_code=304, headers=headers)
    if encoding:
        headers["Content-Encoding"] = encoding
    return Response(content=body, media_type=media_type or asset.media_type, headers=headers)


def warm(paths: list[str | os.PathLike[str]]) -> None:
    """Build every compressed form now, so no request ever waits for one."""
    for path in paths:
        try:
            asset = load(path)
        except OSError:
            continue
        if asset.compressible:
            asset.gzip()
            asset.brotli(wait=True)


def precompress(paths: list[str | os.PathLike[str]],
                out_dir: str | os.PathLike[str] | None = None) -> list[Path]:
    """Write each file's compressed bodies to disk, named by content hash.

    Run when the image is built. Returns the files written. A file that is
    missing or not worth compressing is skipped.
    """
    target = Path(out_dir) if out_dir is not None else PRECOMPRESSED_DIR
    target.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    for path in paths:
        try:
            source = Path(path)
            asset = Asset(source, source.read_bytes(), (0, 0))
        except OSError:
            continue
        if not asset.compressible:
            continue
        bodies = {"gz": gzip.compress(asset.raw, compresslevel=9, mtime=0)}
        if _brotli is not None:
            bodies["br"] = _brotli.compress(asset.raw, quality=11)
        for extension, body in bodies.items():
            out = target / f"{source.name}.{asset.version}.{extension}"
            out.write_bytes(body)
            written.append(out)
    return written


def cache_control_for(path: str | os.PathLike[str], *, versioned: bool) -> str:
    """The caching rule for a file under /static."""
    if versioned:
        return IMMUTABLE
    if Path(path).suffix.lower() in IMAGE_SUFFIXES:
        return RARELY_CHANGES
    return REVALIDATE


def static_files(directory: str | os.PathLike[str]) -> Any:
    """A `/static` mount that adds the caching rules above.

    Text files go through `response` (compressed once, 304 by content hash).
    Everything else is streamed by Starlette as before, with the rule added.
    """
    from urllib.parse import parse_qs

    from starlette.datastructures import Headers
    from starlette.responses import FileResponse
    from starlette.staticfiles import NotModifiedResponse, StaticFiles

    class _CachedStaticFiles(StaticFiles):
        def file_response(self, full_path: Any, stat_result: os.stat_result,
                          scope: Any, status_code: int = 200) -> Response:
            request_headers = Headers(scope=scope)
            query = parse_qs((scope.get("query_string") or b"").decode("latin-1"))
            rule = cache_control_for(full_path, versioned=bool(query.get("v")))
            suffix = Path(full_path).suffix.lower()
            if (status_code == 200 and suffix in COMPRESSIBLE
                    and stat_result.st_size <= MAX_CACHED_BYTES):
                return response(full_path, request_headers, cache_control=rule)
            reply = FileResponse(full_path, status_code=status_code, stat_result=stat_result)
            reply.headers["Cache-Control"] = rule
            if status_code == 200 and self.is_not_modified(reply.headers, request_headers):
                return NotModifiedResponse(reply.headers)
            return reply

    return _CachedStaticFiles(directory=directory)


if __name__ == "__main__":
    for _written in precompress(list(sys.argv[1:])):
        print(f"{_written}  {_written.stat().st_size} bytes")
