"""Cross-platform, location-independent owner launcher. Standard library only."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys
import venv

ROOT = Path(__file__).resolve().parents[1]
QUALIFIED = {"numpy": "2.3.5", "scipy": "1.17.0"}
REQUIRED = ("ecosound/__init__.py", "ecosound/__main__.py", "ecosound/cli.py",
            "ecosound/dsp.py", "ecosound/genome.py", "ecosound/analysis.py",
            "ecosound/evolution.py", "ecosound/audio.py", "ecosound/storage.py",
            "requirements-qualified.txt", "pyproject.toml", "scripts/bootstrap.py")


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def package_status(root=ROOT, expected_source=None):
    root = Path(root).resolve()
    for name in REQUIRED:
        if not (root / name).is_file():
            raise ValueError(f"Required ECOSOUND file is missing: {name}. Extract a complete package; no other checkout will be used.")
    path = root / "PACKAGE-MANIFEST.json"
    if not path.exists():
        if not (root / ".git").exists():
            raise ValueError("PACKAGE-MANIFEST.json is missing. This extracted directory cannot be verified; extract the complete owner ZIP again.")
        if expected_source:
            actual = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
            if actual != expected_source:
                raise ValueError(f"Checkout source mismatch: expected {expected_source}, found {actual}")
        return {"kind": "git_checkout", "verified_files": 0, "source_sha": expected_source}
    if path.stat().st_size > 8_000_000:
        raise ValueError("Package manifest exceeds its size budget")
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("schema") != "ecosound.package.v1" or not isinstance(manifest.get("sha256"), dict):
        raise ValueError("Package manifest has an unsupported or malformed schema")
    source = manifest.get("source_sha", "")
    if not isinstance(source, str) or len(source) != 40 or any(c not in "0123456789abcdef" for c in source):
        raise ValueError("Package manifest has an invalid source commit")
    if expected_source and source != expected_source:
        raise ValueError(f"Package source mismatch: expected {expected_source}, found {source}")
    files = manifest["sha256"]
    for name in (*REQUIRED, "SOURCE.json", "archive/index.json", "archive/manifest.json"):
        if name not in files:
            raise ValueError(f"Package manifest omits required file: {name}")
    for name, expected in files.items():
        if not isinstance(name, str):
            raise ValueError("Package manifest file names must be strings")
        relative = PurePosixPath(name)
        if relative.is_absolute() or ".." in relative.parts or "\\" in name:
            raise ValueError(f"Package manifest has an invalid relative path: {name}")
        target = (root / name).resolve()
        if not target.is_relative_to(root) or not target.is_file():
            raise ValueError(f"Packaged file is missing: {name}")
        if not isinstance(expected, str) or len(expected) != 64 or digest(target) != expected:
            raise ValueError(f"Packaged file failed SHA256 verification: {name}. Extract a fresh complete copy.")
    source_record = json.loads((root / "SOURCE.json").read_text(encoding="utf-8"))
    if not isinstance(source_record, dict) or source_record.get("source_sha") != source:
        raise ValueError("SOURCE.json disagrees with the package manifest")
    return {"kind": "owner_package", "verified_files": len(files), "source_sha": source,
            "dirty_source": bool(source_record.get("dirty_source"))}


def clean_env():
    env = os.environ.copy()
    env.pop("PYTHONPATH", None)
    env.pop("PYTHONHOME", None)
    env["PYTHONNOUSERSITE"] = "1"
    return env


def runtime_status(python):
    code = "import json,sys,pathlib,numpy,scipy,ecosound; print(json.dumps({'python':sys.version.split()[0],'numpy':numpy.__version__,'scipy':scipy.__version__,'origin':str(pathlib.Path(ecosound.__file__).resolve())}))"
    result = subprocess.run([str(python), "-c", code], cwd=ROOT, env=clean_env(), text=True, capture_output=True)
    if result.returncode:
        return None
    try:
        status = json.loads(result.stdout)
    except (ValueError, TypeError):
        return None
    if Path(status.get("origin", "")).resolve() != (ROOT / "ecosound" / "__init__.py").resolve():
        raise ValueError("Python imported ECOSOUND from another location; refusing an accidental checkout fallback")
    return status


def ensure_runtime():
    directory = ROOT / ".venv"
    executable = directory / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if not executable.exists():
        print("Creating ECOSOUND's local Python environment...", flush=True)
        try:
            venv.EnvBuilder(with_pip=True).create(directory)
        except Exception as exc:
            raise ValueError(f"Could not create .venv: {exc}. Install Python's venv/pip support and ensure this folder is writable.") from exc
    status = runtime_status(executable)
    if not status or any(status.get(k) != v for k, v in QUALIFIED.items()):
        print("Installing the qualified NumPy/SciPy environment. First launch requires internet access or ECOSOUND_WHEELHOUSE.", flush=True)
        command = [str(executable), "-m", "pip", "install", "--disable-pip-version-check", "--only-binary=:all:"]
        wheelhouse = os.environ.get("ECOSOUND_WHEELHOUSE")
        if wheelhouse:
            wheels = Path(wheelhouse).resolve()
            if not wheels.is_dir():
                raise ValueError(f"ECOSOUND_WHEELHOUSE is not a directory: {wheels}")
            command += ["--no-index", "--find-links", str(wheels)]
        command += ["-r", str(ROOT / "requirements-qualified.txt")]
        result = subprocess.run(command, cwd=ROOT, env=clean_env())
        if result.returncode:
            raise ValueError(f"Dependency installation failed (exit {result.returncode}). Check internet access or provide a wheel directory with ECOSOUND_WHEELHOUSE; ECOSOUND was not started.")
        status = runtime_status(executable)
    if not status or any(status.get(k) != v for k, v in QUALIFIED.items()):
        raise ValueError("The local environment does not contain the qualified dependency versions")
    return executable, status


def launch_server(executable, command):
    # POSIX exec preserves the launcher process identity. Windows' CRT execve
    # does not reliably quote argv paths with spaces and may exit before the
    # child returns. CreateProcess via subprocess performs Windows argument
    # quoting and waits for the actual server status.
    if sys.platform == "win32":
        try:
            return subprocess.run(command, cwd=ROOT, env=clean_env()).returncode
        except KeyboardInterrupt:
            return 130
    os.execve(str(executable), command, clean_env())
    raise AssertionError("POSIX execve unexpectedly returned")


def main(argv=None):
    options = argparse.ArgumentParser(add_help=False)
    options.add_argument("--verify-package", action="store_true")
    options.add_argument("--check", action="store_true")
    options.add_argument("--expected-source")
    args, forward = options.parse_known_args(argv)
    try:
        if not (3, 11) <= sys.version_info[:2] <= (3, 14):
            raise ValueError("ECOSOUND's pinned environment requires Python 3.11-3.14; Python 3.11 and 3.12 are the CI qualification targets")
        package = package_status(expected_source=args.expected_source)
        if args.verify_package:
            if forward:
                raise ValueError("--verify-package cannot be combined with server arguments")
            print(json.dumps({"verified": True, "root": str(ROOT), **package}, indent=2))
            return 0
        executable, runtime = ensure_runtime()
        if args.check:
            if forward:
                raise ValueError("--check cannot be combined with server arguments")
            print(json.dumps({"ready": True, "root": str(ROOT), "executable": str(executable),
                              "runtime": runtime, "package": package}, indent=2))
            return 0
        if not (ROOT / "archive" / "index.json").is_file():
            raise ValueError("The instrument archive is missing. Extract the complete owner package or follow README.md to create an archive.")
        os.chdir(ROOT)
        command = [str(executable), "-m", "ecosound", "serve", "--archive", str(ROOT / "archive"),
                   "--workspace", str(ROOT / ".ecosound-local"), *forward]
        sys.stdout.flush()
        return launch_server(executable, command)
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f"ECOSOUND: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
