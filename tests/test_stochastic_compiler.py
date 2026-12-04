"""Exact seeded profile must remain separate from the historical default."""
import json
from pathlib import Path
import shutil
import tempfile
import unittest
import numpy as np
from ecosound.dsp import RenderConfig, render
from ecosound.genome import SCHEMA_VERSION, make_node
from native_compiler.compiler import CompileError, compile_genome, export
from native_compiler.qualify import build, compare, raw_native, SUFFIX

class SeededCompilerTests(unittest.TestCase):
    def test_default_rejects(self):
        genome={"schema":SCHEMA_VERSION,"nodes":[make_node("noise")],"output":0}
        with self.assertRaises(CompileError):compile_genome(genome)
        for seed in (-1,2**63,True,1.2):
            with self.assertRaises(CompileError):compile_genome(genome,stochastic_seed=seed)
        _,ir,source,manifest=compile_genome(genome,stochastic_seed=0)
        self.assertEqual(ir["stochastic"]["render_seed"],0)
        self.assertEqual(manifest["profile"],"DESKTOP-F64-PCG64-COMPILE-SEED")
        self.assertIn("pcg_word",source)

    @unittest.skipUnless(shutil.which("gcc") or shutil.which("clang"),"C11 compiler unavailable")
    def test_seeded_whole_graphs(self):
        cc=shutil.which("gcc") or shutil.which("clang")
        fixtures=[
            [make_node("noise",params={"color":-.75,"seed_offset":17})],
            [make_node("noise",params={"color":.82,"seed_offset":65535}),make_node("lowpass",[0])],
            [make_node("hold",params={"rate":200,"smooth":0}),make_node("sine",[0],{"fm":.4})],
            [make_node("hold",params={"rate":13,"smooth":.15,"seed_offset":9}),make_node("noise"),make_node("mul",[1,0])],
        ]
        for rate in (44100,48000):
            for index,nodes in enumerate(fixtures):
                for seed in (0,2**63-1):
                    with self.subTest(rate=rate,index=index,seed=seed), tempfile.TemporaryDirectory(prefix="ECOsound seeded ") as folder:
                        root=Path(folder)
                        genome={"schema":SCHEMA_VERSION,"seed":2**63-1-index,"gain":.35,"nodes":nodes,"output":len(nodes)-1}
                        g=root/"genome-input.json";g.write_text(json.dumps(genome),encoding="utf-8")
                        meta=export(g,root,rate,stochastic_seed=seed)
                        self.assertEqual(meta["stochastic"]["render_seed"],seed)
                        exe=root/("audition"+SUFFIX)
                        build(cc,root/"instrument.c",exe,["-DECO_RUNNER"])
                        config=RenderConfig(sample_rate=rate,duration=.23,gate=.15,seed=seed,pitch=220,oversample=1)
                        actual,_=raw_native(exe,root/"native",config,17,cwd=root)
                        other,_=raw_native(exe,root/"partition",config,1024,cwd=root)
                        self.assertTrue(np.array_equal(actual,other))
                        receipt=compare(actual,render(genome,config).samples)
                        self.assertTrue(receipt["pass"],receipt)
