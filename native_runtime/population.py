"""Admit the independently replayed 24-genome discovery roster to the native bank."""
from __future__ import annotations
import json
from pathlib import Path
from ecosound.genome import genome_id
from ecosound.storage import source_manifest

ROSTER = "dd7a495ea94f cc73b26afa04 2a2308a466e2 837c84359075 7c9533148cb7 186a99af5fb8 259b3c3b3eac dee59d3ccd99 5a91121d4a29 35bf4d3ccb74 ecf0a6a9450f f6ae1e576670 16a01298e7ed 1d45d0f676cd 52a2b23e4fc2 befe494fa584 206c63cd1f9a b7d6159e7f72 e70f85b75646 1a082584bc32 01cef948f438 1818f72ec008 3f165b05a4c7 1604a9d8cfc2".split()

def read(path):
    return Path(path).read_text(encoding="utf-8")

def load_population(folder):
    folder=Path(folder).resolve()
    report=json.loads(read(folder/"report.json"))
    if (report.get("schema")!="ecosound.discovery-runtime.v1" or report.get("seed")!=20261204
        or report.get("budget_per_mode")!=256 or report.get("source_manifest")!=source_manifest()
        or report.get("map_elites_resumption")!="PASS" or not report.get("selection_complete")):
        raise ValueError("discovery provenance or completeness mismatch")
    selected=report["selected"]
    if [r["genome_id"][:12] for r in selected]!=ROSTER or len(report["rejected"])!=7:
        raise ValueError("discovery roster or rejection ledger changed")
    result=[]
    for row in selected:
        gid=row["genome_id"]; stem="eco-"+gid[:12]; d=folder/"instruments"/stem
        g=d/"genome.json"; record=d/"qualification.json"
        if genome_id(json.loads(read(g)))!=gid:
            raise ValueError(f"genome identity mismatch: {stem}")
        meta=json.loads(read(record))
        if (meta.get("genome_id")!=gid or meta.get("source_manifest")!=source_manifest()
            or any(meta.get(k)!=row[k] for k in ("name","candidate_id","campaign_id","parents","generation"))
            or len(meta.get("native_matches",[]))!=4 or not all(m.get("pass") for m in meta["native_matches"])):
            raise ValueError(f"discovery qualification mismatch: {stem}")
        result.append((stem,g,record))
    return result,report

def verify_at_rate(cc,dest,genome,rate):
    from tempfile import TemporaryDirectory
    from ecosound.dsp import RenderConfig,render
    from native_compiler.qualify import build,compare,raw_native,SUFFIX
    from native_runtime.discover import PROBES
    results=[]; g=json.loads(read(genome))
    with TemporaryDirectory(prefix="ECOsound independent rate probe ") as tmp:
        tmp=Path(tmp); exe=tmp/("audition"+SUFFIX)
        build(cc,dest/"instrument.c",exe,["-DECO_RUNNER"])
        for i,(pitch,vel,duration,gate) in enumerate(PROBES):
            rc=RenderConfig(sample_rate=rate,pitch=pitch,velocity=vel,duration=duration,gate=gate,seed=0,oversample=1)
            raw,_=raw_native(exe,tmp/f"probe-{i}",rc,128,cwd=tmp)
            result=compare(raw,render(g,rc).samples)
            if not result["pass"] or result["pcm16_max_lsb"]>1:
                raise ValueError(f"native waveform gate failed: {genome} at {rate}: {result}")
            results.append(result)
    return results
