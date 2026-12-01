"""Build a source-bound, independently launchable owner ZIP with streaming I/O."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
DIRECTORIES = ("ecosound", "scripts", "tests", "docs", "examples", "experiments",
               "archive", "campaigns", "evidence", ".github")
ROOT_FILES = ("README.md", "LICENSE", "pyproject.toml", "requirements-qualified.txt",
              "Start-ECOSOUND.cmd", "start-ecosound.sh", ".gitignore", ".gitattributes")
REQUIRED = ("README.md", "pyproject.toml", "requirements-qualified.txt", "Start-ECOSOUND.cmd",
            "start-ecosound.sh", "scripts/bootstrap.py", "ecosound/__main__.py",
            "ecosound/dsp.py", "archive/index.json", "archive/manifest.json")


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


def collect(root):
    selected = {}
    for name in (*ROOT_FILES, *(path.name for path in root.glob("*.md"))):
        path = root / name
        if path.is_file():
            selected[name] = path
    for directory in DIRECTORIES:
        base = root / directory
        if not base.exists():
            continue
        for path in sorted(base.rglob("*")):
            if path.is_symlink():
                raise ValueError(f"Owner package cannot contain symlinks: {path.relative_to(root)}")
            if not path.is_file() or "__pycache__" in path.parts or path.suffix in (".pyc", ".pyo", ".tmp", ".log"):
                continue
            selected[path.relative_to(root).as_posix()] = path
    for name in REQUIRED:
        if name not in selected:
            raise ValueError(f"Owner package is incomplete: {name}")
    return selected


def json_bytes(value):
    return (json.dumps(value, indent=2, sort_keys=True, allow_nan=False) + "\n").encode("utf-8")


def build(root, output, source_sha=None, allow_dirty=False):
    root, output = Path(root).resolve(), Path(output).resolve()
    actual_sha = git(root, "rev-parse", "HEAD")
    if source_sha and actual_sha != source_sha:
        raise ValueError(f"Source mismatch: expected {source_sha}, found {actual_sha}")
    status = git(root, "status", "--porcelain", "--untracked-files=normal")
    if status and not allow_dirty:
        raise ValueError("Owner packages require a clean checkout. Commit completed work first; --allow-dirty is only for a labeled local rehearsal.")
    epoch = int(git(root, "show", "-s", "--format=%ct", "HEAD"))
    files = collect(root)
    if output in files.values():
        raise ValueError("Output ZIP cannot overwrite a packaged source file")
    hashes = {name: sha256(path) for name, path in sorted(files.items())}
    sizes = {name: path.stat().st_size for name, path in files.items()}
    scientific = {name: hashes[f"ecosound/{name}"] for name in
                  ("genome.py", "dsp.py", "analysis.py", "evolution.py")}
    source_record = {"schema": "ecosound.package-source.v1", "repository": "techrote/ECOsound",
                     "source_sha": actual_sha, "commit_epoch": epoch, "dirty_source": bool(status),
                     "worktree_status": status.splitlines(), "scientific_sha256": scientific,
                     "qualified_dependencies": {"numpy": "2.3.5", "scipy": "1.17.0"},
                     "qualification": "local dirty rehearsal" if status else "clean committed source"}
    metadata = {"SOURCE.json": json_bytes(source_record)}
    hashes["SOURCE.json"] = hashlib.sha256(metadata["SOURCE.json"]).hexdigest()
    sizes["SOURCE.json"] = len(metadata["SOURCE.json"])
    metadata["PACKAGE-MANIFEST.json"] = json_bytes({"schema": "ecosound.package.v1",
          "source_sha": actual_sha, "sha256": hashes, "bytes": sizes})
    stamp = datetime.fromtimestamp(max(epoch, 315532800), timezone.utc).timetuple()[:6]
    output.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".ecosound-owner-", suffix=".zip.tmp", dir=output.parent)
    os.close(fd)
    temporary = Path(temporary)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as archive:
            for name in sorted(set(files) | set(metadata)):
                info = zipfile.ZipInfo("ECOSOUND/" + name, date_time=stamp)
                info.compress_type = zipfile.ZIP_DEFLATED
                info.create_system = 3
                info.external_attr = (0o100755 if name.endswith(".sh") else 0o100644) << 16
                if name in metadata:
                    archive.writestr(info, metadata[name], compress_type=zipfile.ZIP_DEFLATED, compresslevel=6)
                else:
                    observed = hashlib.sha256()
                    with files[name].open("rb") as source, archive.open(info, "w", force_zip64=True) as destination:
                        for chunk in iter(lambda: source.read(1 << 20), b""):
                            destination.write(chunk)
                            observed.update(chunk)
                    if observed.hexdigest() != hashes[name]:
                        raise ValueError(f"Source changed while packaging: {name}; retry from a stable checkout")
        if git(root, "rev-parse", "HEAD") != actual_sha:
            raise ValueError("Source commit changed while packaging")
        if not allow_dirty and git(root, "status", "--porcelain", "--untracked-files=normal"):
            raise ValueError("Checkout changed while packaging")
        os.replace(temporary, output)
    finally:
        temporary.unlink(missing_ok=True)
    digest = sha256(output)
    output.with_suffix(output.suffix + ".sha256").write_text(f"{digest}  {output.name}\n", encoding="ascii")
    return {"schema": "ecosound.package-result.v1", "path": str(output), "source_sha": actual_sha,
            "sha256": digest, "bytes": output.stat().st_size, "files": len(files) + len(metadata),
            "dirty_source": bool(status), "scientific_sha256": scientific}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--source-sha")
    parser.add_argument("--allow-dirty", action="store_true")
    args = parser.parse_args(argv)
    try:
        print(json.dumps(build(args.root, args.output, args.source_sha, args.allow_dirty), indent=2))
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        parser.exit(2, f"ECOSOUND package: {exc}\n")


if __name__ == "__main__":
    main()
