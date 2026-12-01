"""Fresh deterministic campaigns plus exact reproduction of their discoveries."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from ecosound.storage import environment_info, read_json, source_manifest, write_json
from qualify_archive_audio import qualify


def command(*args):
    result = subprocess.run([sys.executable, "-m", "ecosound", *map(str, args)], cwd=ROOT,
                            capture_output=True, text=True, timeout=180)
    if result.returncode:
        raise RuntimeError(f"CLI failed ({result.returncode}): {args}\n{result.stdout}\n{result.stderr}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path("dist/qualification/campaign-smoke.json"))
    args = parser.parse_args(argv)
    with tempfile.TemporaryDirectory(prefix="ECOSOUND fresh campaign ") as folder:
        temporary, summaries = Path(folder), []
        for workers in (1, 2):
            destination = temporary / f"workers-{workers}"
            command("campaign", "--output", destination, "--name", "ci-reproduction", "--seed", 4521,
                    "--evaluations", 96, "--workers", workers, "--sample-rate", 8000, "--duration", .16)
            summaries.append(read_json(destination / "summary.json"))
        if summaries[0]["state_signature"] != summaries[1]["state_signature"]:
            raise RuntimeError("Worker-count change altered deterministic campaign state")
        archive = temporary / "fresh-archive"
        command("curate", "--campaign", temporary / "workers-1", "--output", archive,
                "--count", 3, "--sample-rate", 16000, "--oversample", 2)
        qualification = qualify(archive)
        if not qualification["passed"] or qualification["instrument_count"] < 3:
            raise RuntimeError("Fresh discovery archive did not strictly reproduce three retained descendants")
        report = {"schema": "ecosound.ci-smoke.v1", "passed": True,
                  "source_sha": os.environ.get("ECOSOUND_SOURCE_SHA"),
                  "source": source_manifest(), "environment": environment_info(),
                  "worker_counts": [1, 2], "campaigns": summaries,
                  "fresh_archive_qualification": qualification}
        write_json(args.output, report)
        print(json.dumps({"passed": True, "evaluations": 192, "state_signature": summaries[0]["state_signature"],
                          "instruments": qualification["instrument_count"], "phrase_notes": qualification["phrase_note_count"]}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
