"""Read session log files, plain or zstd-compressed, as a list of lines.

Codex compresses older rollouts to ``rollout-*.jsonl.zst``. The core stays
stdlib-only, so decompression tries, in order:

1. ``compression.zstd`` (standard library, Python 3.14+)
2. the ``zstandard`` package, if installed (``pip install 'reforge[zstd]'``)
3. the ``zstd`` command-line tool on ``PATH`` (``zstd -dc <file>``)

If none is available, `read_lines` raises `DecompressorUnavailable` and the
caller decides what to do (``reforge list`` shows the session with a marker).

Text is decoded as UTF-8 with ``errors="replace"`` so one bad byte cannot take
down a whole listing, and lines are split on ``"\\n"`` only: ``str.splitlines``
also splits on Unicode line separators that can appear inside JSON strings.
"""
from __future__ import annotations

import shutil
import subprocess
from typing import List, Optional

ZSTD_SUFFIX = ".zst"


class DecompressorUnavailable(OSError):
    """No way to decompress a ``.zst`` file on this machine."""


def is_compressed(path: str) -> bool:
    return str(path).endswith(ZSTD_SUFFIX)


def _decompress_stdlib(path: str) -> Optional[bytes]:
    try:
        from compression import zstd  # type: ignore[import-not-found]  # Python 3.14+
    except ImportError:
        return None
    with open(path, "rb") as f:
        return zstd.decompress(f.read())


def _decompress_zstandard(path: str) -> Optional[bytes]:
    try:
        import zstandard  # type: ignore[import-not-found]
    except ImportError:
        return None
    # stream_reader copes with frames that do not record their content size.
    with open(path, "rb") as f:
        with zstandard.ZstdDecompressor().stream_reader(f) as reader:
            return reader.read()


def _decompress_cli(path: str) -> Optional[bytes]:
    exe = shutil.which("zstd")
    if not exe:
        return None
    proc = subprocess.run([exe, "-dc", "--", path], capture_output=True, check=False)
    if proc.returncode != 0:
        msg = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        raise OSError(f"zstd failed on {path}: {msg[-1] if msg else proc.returncode}")
    return proc.stdout


_DECOMPRESSORS = (_decompress_stdlib, _decompress_zstandard, _decompress_cli)


def zstd_available() -> bool:
    try:
        from compression import zstd  # type: ignore[import-not-found]  # noqa: F401
        return True
    except ImportError:
        pass
    try:
        import zstandard  # type: ignore[import-not-found]  # noqa: F401
        return True
    except ImportError:
        pass
    return shutil.which("zstd") is not None


def read_bytes(path: str) -> bytes:
    if not is_compressed(path):
        with open(path, "rb") as f:
            return f.read()
    for fn in _DECOMPRESSORS:
        data = fn(path)
        if data is not None:
            return data
    raise DecompressorUnavailable(
        "no zstd decompressor available (install `zstd` or `pip install 'reforge[zstd]'`)"
    )


def decode_lines(data: bytes) -> List[str]:
    return data.decode("utf-8", errors="replace").split("\n")


def read_lines(path: str) -> List[str]:
    """All lines of a session file, decompressed and decoded leniently."""
    return decode_lines(read_bytes(path))
