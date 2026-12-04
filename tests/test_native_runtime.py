"""Hosted tests use the existing workflow and source-bound artifact publication."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from native_compiler.compiler import export

ROOT=Path(__file__).resolve().parents[1]
HERE=ROOT/"native_runtime"

class NativePerformanceTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("gcc") or shutil.which("clang"),"C11 compiler unavailable")
    def test_native_voice_contract(self):
        cc=shutil.which("gcc") or shutil.which("clang")
        with tempfile.TemporaryDirectory(prefix="ECOsound voice contract ") as temp:
            temp=Path(temp)
            genome=sorted((ROOT/"archive/genomes").glob("*.json"))[0]
            export(genome,temp,44100)
            exe=temp/("contract.exe" if os.name=="nt" else "contract")
            subprocess.run([cc,"-std=c11","-O2","-ffp-contract=off","-fno-fast-math",
                "-I",str(temp),str(HERE/"contract.c"),"-lm","-o",str(exe)],check=True,timeout=120)
            subprocess.run([str(exe)],check=True,timeout=30)

    @unittest.skipUnless(os.environ.get("ECOSOUND_SOURCE_SHA") and os.environ.get("CI"),
                         "full population performance campaign is hosted")
    def test_hosted_performance_population(self):
        cc="clang" if os.name!="nt" and sys.version_info[:2]==(3,11) else "gcc"
        self.assertIsNotNone(shutil.which(cc))
        out=ROOT/"dist"/"evolved-runtime"
        command=[sys.executable,"-m","native_runtime.qualify","--out",str(out),"--cc",cc,
                 "--source-sha",os.environ["ECOSOUND_SOURCE_SHA"]]
        if cc=="clang":command.append("--sanitize")
        subprocess.run(command,cwd=ROOT,check=True,timeout=900)
        report=json.loads((out/"qualification.json").read_text())
        self.assertEqual(report["extracted_native_executions"],16)
        self.assertEqual(len(report["rows"]),16)
        self.assertEqual(sum(len(row["timings"]) for row in report["rows"]),256)
        if os.name=="nt":
            self.assertEqual(report["studio_build"],"PASS")
            self.assertEqual(report["studio_extracted_self_test"],"PASS")
