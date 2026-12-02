"""Native compilation contract and hosted population qualification.
The scientific reference tests remain unchanged; use the established CI runner.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

import numpy as np
from ecosound.dsp import RenderConfig, render
from ecosound.genome import SCHEMA_VERSION, make_node
from native_compiler.compiler import compile_genome, export
from native_compiler.qualify import build, compare, raw_native, SUFFIX

ROOT = Path(__file__).resolve().parents[1]

class NativeCompilerTests(unittest.TestCase):
    def test_all_evolved_graphs_translate(self):
        paths = sorted((ROOT / "archive/genomes").glob("*.json"))
        self.assertEqual(len(paths), 8)
        for path in paths:
            with self.subTest(path=path.name):
                g = json.loads(path.read_text(encoding="utf-8"))
                _, ir, source, meta = compile_genome(g)
                self.assertIn(ir["genome_id"], source)
                self.assertEqual(meta["genome_id"], ir["genome_id"])
                self.assertEqual(source, compile_genome(g)[2])

    @unittest.skipUnless(shutil.which("gcc") or shutil.which("clang"), "C11 compiler unavailable")
    def test_signed_zero_and_tiny_impulse(self):
        # A positive subnormal impulse rate is valid under the original schema.
        # Its next event is beyond the stream bound. No float->integer overflow.
        # Negative zero in nonnegative fields must never generate a C -- token.
        cc = shutil.which("gcc") or shutil.which("clang")
        g = {"schema": SCHEMA_VERSION, "seed": 0, "gain": 0.35,
             "nodes": [make_node("impulse", params={"rate": 1e-308, "width": 32}),
                       make_node("sine"), make_node("add", [0, 1], {"balance": -0.0})],
             "output": 2}
        with tempfile.TemporaryDirectory(prefix="ecosound boundary ") as work:
            work = Path(work)
            path = work / "boundary.json"
            path.write_text(json.dumps(g), encoding="utf-8")
            export(path, work, 44100)
            exe = work / ("boundary" + SUFFIX)
            build(cc, work / "instrument.c", exe, ["-DECO_RUNNER"],
                  sanitize=os.name != "nt" and "clang" in Path(cc).name)
            config = RenderConfig(sample_rate=44100, duration=.1, gate=.06, oversample=1)
            actual, _ = raw_native(exe, work / "sound", config, 17, cwd=work)
            self.assertTrue(compare(actual, render(g, config).samples)["pass"])

    @unittest.skipUnless(os.environ.get("ECOSOUND_SOURCE_SHA") and os.environ.get("CI"),
                         "full population campaign is opt-in via the established CI")
    def test_hosted_native_population(self):
        # Original CI has Linux and Windows jobs for Python 3.11 and 3.12.
        # Keep the compiler campaign on that existing, qualified workflow.
        if os.name == "nt":
            cc, rate, sanitize = "gcc", 44100, False
        elif sys.version_info[:2] == (3, 11):
            cc, rate, sanitize = "clang", 48000, True
        else:
            cc, rate, sanitize = "gcc", 44100, False
        self.assertIsNotNone(shutil.which(cc), f"required hosted toolchain unavailable: {cc}")
        output = ROOT / "dist" / f"native-{cc}-{rate}"
        command = [sys.executable, "-m", "native_compiler.qualify", "--cc", cc,
                   "--sample-rate", str(rate), "--out", str(output),
                   "--source-sha", os.environ["ECOSOUND_SOURCE_SHA"]]
        if sanitize:
            command.append("--sanitize")
        subprocess.run(command, cwd=ROOT, check=True, timeout=900)
        receipt = json.loads((output / "package-verification.json").read_text())
        self.assertEqual(receipt["extracted_native_executions"], 16)
        # The complete bundle is inside the checked ZIP; avoid duplicate CI artifacts.
        shutil.rmtree(output / "bundle")

if __name__ == "__main__":
    unittest.main()
