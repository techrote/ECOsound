"""Small, inspectable persistence and provenance helpers."""

from __future__ import annotations

import hashlib
import gzip
import json
import os
import platform
import sys
import tempfile
from pathlib import Path
from typing import Any

import numpy as np
import scipy

from . import ENGINE_VERSION, __version__


def read_json(path: str | Path, max_bytes: int = 64_000_000) -> Any:
    path = Path(path)
    if not path.exists() and path.with_name(path.name + ".gz").exists():
        path = path.with_name(path.name + ".gz")
    if path.stat().st_size > max_bytes:
        raise ValueError(f"JSON exceeds the {max_bytes}-byte input budget: {path}")
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as handle:
        payload = handle.read(max_bytes + 1)
    if len(payload) > max_bytes:
        raise ValueError(f"Expanded JSON exceeds its input budget: {path}")
    return json.loads(payload, parse_constant=lambda s: (_ for _ in ()).throw(ValueError(f"Nonfinite JSON number: {s}")))


def compress_record(path: str | Path) -> None:
    """Losslessly compress a complete record, verifying before removing the source."""
    import shutil
    path = Path(path)
    destination = path.with_name(path.name + ".gz")
    temporary = destination.with_name(destination.name + ".tmp")
    original = file_hash(path)
    with path.open("rb") as source, temporary.open("wb") as output:
        with gzip.GzipFile(fileobj=output, mode="wb", filename="", mtime=0, compresslevel=6) as compressed:
            shutil.copyfileobj(source, compressed)
    digest = hashlib.sha256()
    with gzip.open(temporary, "rb") as restored:
        for block in iter(lambda: restored.read(1 << 20), b""):
            digest.update(block)
    if digest.hexdigest() != original:
        raise ValueError(f"Compressed record did not verify: {path}")
    os.replace(temporary, destination)
    path.unlink()


def expand_record(path: str | Path) -> None:
    import shutil
    path = Path(path)
    compressed = path.with_name(path.name + ".gz")
    if path.exists() or not compressed.exists():
        return
    temporary = path.with_name(path.name + ".expanding")
    try:
        with gzip.open(compressed, "rb") as source, temporary.open("wb") as output:
            shutil.copyfileobj(source, output)
        os.replace(temporary, path)
    finally:
        if temporary.exists():
            temporary.unlink()


def write_json(path: str | Path, value: Any) -> None:
    """Atomically replace a complete JSON document in its own directory."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(value, handle, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def file_hash(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def array_hash(samples: np.ndarray) -> str:
    return hashlib.sha256(np.asarray(samples, dtype="<f8").tobytes()).hexdigest()


def environment_info() -> dict[str, str]:
    return {
        "ecosound": __version__, "engine": ENGINE_VERSION,
        "python": platform.python_version(), "numpy": np.__version__,
        "scipy": scipy.__version__, "system": platform.system(),
        "machine": platform.machine(), "byteorder": sys.byteorder,
    }


def source_manifest() -> dict[str, Any]:
    """Bind scientific results to the implemented engine, including dirty work."""
    package = Path(__file__).resolve().parent
    files = {name: file_hash(package / name) for name in
             ("genome.py", "dsp.py", "analysis.py", "evolution.py") if (package / name).exists()}
    payload = json.dumps(files, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {"schema": "ecosound.source.v1", "files": files,
            "sha256": hashlib.sha256(payload).hexdigest(), "engine_version": ENGINE_VERSION}


def load_genome(path: str | Path) -> dict[str, Any]:
    value = read_json(path, max_bytes=2_000_000)
    if isinstance(value, dict) and "genome" in value:
        value = value["genome"]
    from .genome import validate_genome
    validate_genome(value)
    return value
