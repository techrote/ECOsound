"""Exercise the actual extracted Windows/POSIX launcher from an unrelated cwd."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]


def digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def invocation(root, args):
    if os.name == "nt":
        # cmd.exe does not parse the CRT-style escaping used for a list of
        # subprocess arguments. Supply one raw command line with the required
        # outer quote pair for /s /c; no CALL or second expansion is needed.
        # All arguments here are controlled by this smoke harness.
        comspec = os.environ.get("COMSPEC", str(Path(os.environ["SystemRoot"]) / "System32/cmd.exe"))
        words = [str(root / "Start-ECOSOUND.cmd"), *map(str, args)]
        if any(any(c in word for c in '"%\r\n') for word in words):
            raise ValueError("Unsupported metacharacter in controlled launcher smoke argument")
        return '"' + comspec + '" /d /v:off /s /c "' + " ".join('"' + word + '"' for word in words) + '"'
    return ["/bin/sh", str(root / "start-ecosound.sh"), *map(str, args)]


def json_tail(text):
    decoder = json.JSONDecoder()
    for index in range(len(text)):
        if text[index] != "{":
            continue
        try:
            value, end = decoder.raw_decode(text[index:])
            if not text[index + end:].strip():
                return value
        except json.JSONDecodeError:
            pass
    raise ValueError("Launcher output did not finish with a JSON status report")


def stop(process):
    if process.poll() is not None:
        return
    if os.name == "nt":
        taskkill = Path(os.environ["SystemRoot"]) / "System32/taskkill.exe"
        subprocess.run([str(taskkill), "/PID", str(process.pid), "/T", "/F"], capture_output=True)
    else:
        process.terminate()
    try:
        process.wait(timeout=10)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=10)


def exercise(package, expected_source, wheelhouse, tests):
    with tempfile.TemporaryDirectory(prefix="ECOSOUND owner smoke ") as folder:
        temporary = Path(folder)
        extracted = temporary / "fresh extraction with spaces"
        extracted.mkdir()
        with zipfile.ZipFile(package) as archive:
            for entry in archive.infolist():
                if not (extracted / entry.filename).resolve().is_relative_to(extracted.resolve()):
                    raise ValueError("Package entry escapes its extraction directory")
            archive.extractall(extracted)
        root = extracted / "ECOSOUND"
        cwd = temporary / "unrelated working directory"
        cwd.mkdir()
        env = os.environ.copy()
        env.update(ECOSOUND_PYTHON=sys.executable, ECOSOUND_NO_PAUSE="1", CI="true", PYTHONPATH=str(ROOT))
        if wheelhouse:
            env["ECOSOUND_WHEELHOUSE"] = str(Path(wheelhouse).resolve())
        else:
            env.pop("ECOSOUND_WHEELHOUSE", None)

        def run(name, args, code=0, contains=None, environ=None, timeout=300):
            print(f"Owner smoke: {name}", flush=True)
            started = time.perf_counter()
            result = subprocess.run(invocation(root, args), cwd=cwd, env=environ or env,
                                    capture_output=True, text=True, timeout=timeout)
            output = result.stdout + result.stderr
            passed = result.returncode == code and (contains is None or contains.casefold() in output.casefold())
            tests.append({"name": name, "passed": passed, "exit_status": result.returncode,
                          "elapsed_s": time.perf_counter() - started})
            if not passed:
                raise AssertionError(f"{name}: expected exit {code}, got {result.returncode}; expected text={contains!r}\n{output[-12000:]}")
            return result

        source = json.loads((root / "SOURCE.json").read_text(encoding="utf-8"))
        if source["source_sha"] != expected_source:
            raise ValueError("Input ZIP was not built from the requested source")
        run("complete package verifies without dependencies", ["--verify-package", "--expected-source", expected_source], contains='"verified": true')
        if (root / ".venv").exists():
            raise AssertionError("Verification unexpectedly created a Python environment")
        wrong = "0" * 40 if expected_source != "0" * 40 else "1" * 40
        run("wrong source commit refused", ["--verify-package", "--expected-source", wrong], code=2, contains="source mismatch")
        manifest = root / "PACKAGE-MANIFEST.json"
        original_manifest = manifest.read_bytes()
        manifest.unlink()
        try:
            run("missing manifest refused", ["--check"], code=2, contains="manifest.json is missing")
        finally:
            manifest.write_bytes(original_manifest)
        corrupt = json.loads(original_manifest)
        corrupt["sha256"]["README.md"] = "0" * 64
        manifest.write_text(json.dumps(corrupt), encoding="utf-8")
        try:
            run("manifest payload mismatch refused", ["--check"], code=2, contains="SHA256 verification")
        finally:
            manifest.write_bytes(original_manifest)
        dsp = root / "ecosound/dsp.py"
        original_dsp = dsp.read_bytes()
        dsp.write_bytes(original_dsp + b"\n# intentional package smoke corruption\n")
        try:
            run("corrupted source refused", ["--check"], code=2, contains="SHA256 verification")
        finally:
            dsp.write_bytes(original_dsp)
        dsp.unlink()
        try:
            run("missing module cannot fall back to checkout", ["--check"], code=2, contains="Required ECOSOUND file is missing")
        finally:
            dsp.write_bytes(original_dsp)
        if (root / ".venv").exists():
            raise AssertionError("Incomplete packages installed dependencies before verification")
        no_python = env.copy()
        no_python.pop("ECOSOUND_PYTHON", None)
        no_python["PATH"] = str(cwd)
        run("missing Python explains installation", ["--check"], code=3, contains="could not find Python", environ=no_python)
        result = run("first launch creates isolated qualified environment", ["--check", "--expected-source", expected_source], contains='"ready": true')
        runtime = json_tail(result.stdout)
        if Path(runtime["runtime"]["origin"]).resolve() != (root / "ecosound/__init__.py").resolve():
            raise AssertionError("Extracted launcher imported another checkout")
        if not Path(runtime["executable"]).is_file():
            raise AssertionError("Local environment executable is missing")
        existing = env.copy()
        existing.pop("ECOSOUND_PYTHON", None)
        run("repeat launch uses existing local environment", ["--check"], contains='"ready": true', environ=existing)
        run("server argument failure propagates", ["--no-browser", "--port", "0"], code=2, contains="port")
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        print("Owner smoke: actual launcher serves packaged archive and audio", flush=True)
        logfile = temporary / "server.log"
        with logfile.open("w", encoding="utf-8") as handle:
            process = subprocess.Popen(invocation(root, ["--no-browser", "--port", str(port), "--expected-source", expected_source]),
                                       cwd=cwd, env=existing, stdout=handle, stderr=subprocess.STDOUT)
            try:
                base, deadline = f"http://127.0.0.1:{port}", time.monotonic() + 45
                while True:
                    try:
                        with urllib.request.urlopen(base + "/api/status", timeout=1) as response:
                            status = json.load(response)
                        break
                    except (urllib.error.URLError, TimeoutError, ConnectionError):
                        if process.poll() is not None or time.monotonic() >= deadline:
                            raise AssertionError("Extracted server did not start: " + logfile.read_text(encoding="utf-8", errors="replace"))
                        time.sleep(.15)
                with urllib.request.urlopen(base + "/", timeout=5) as response:
                    if b"ECOSOUND" not in response.read():
                        raise AssertionError("Laboratory HTML was not served")
                with urllib.request.urlopen(base + "/archive/index.json", timeout=5) as response:
                    index = json.load(response)
                if not index["instruments"]:
                    raise AssertionError("Packaged instrument population is empty")
                first = index["instruments"][0]
                with urllib.request.urlopen(base + first["audio_url"], timeout=5) as response:
                    audio = response.read()
                if not audio.startswith(b"RIFF") or audio != (root / "archive/audio" / f"{first['id']}.wav").read_bytes():
                    raise AssertionError("Served audio differs from the packaged WAV")
                tests.append({"name": "actual launcher serves packaged archive and audio", "passed": True,
                              "instrument_count": len(index["instruments"]), "audio_id": first["id"],
                              "audio_sha256": hashlib.sha256(audio).hexdigest(), "status": status})
            finally:
                stop(process)
        return {"runtime": runtime["runtime"], "source_sha": source["source_sha"],
                "dirty_source": source["dirty_source"], "launcher": "Start-ECOSOUND.cmd" if os.name == "nt" else "start-ecosound.sh"}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path)
    parser.add_argument("--source-sha", required=True)
    parser.add_argument("--wheelhouse", type=Path)
    parser.add_argument("--output", type=Path, default=Path("dist/qualification/owner-smoke.json"))
    args = parser.parse_args(argv)
    tests = []
    report = {"schema": "ecosound.owner-smoke.v1", "passed": False, "platform": platform.platform(),
              "python": platform.python_version(), "package_sha256": digest(args.package),
              "source_sha": args.source_sha, "tests": tests,
              "scope": "Actual extracted launcher; independent cwd with spaces; no inherited Python import path."}
    try:
        report.update(exercise(args.package.resolve(), args.source_sha, args.wheelhouse, tests))
        report["passed"] = True
    except Exception as exc:
        report["error"] = f"{type(exc).__name__}: {exc}"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "tests"}, indent=2))
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
