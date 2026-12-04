"""Admit the independently replayed 24-genome discovery roster to the native bank."""
from __future__ import annotations
import json
from pathlib import Path
from ecosound.genome import genome_id
from ecosound.storage import source_manifest

ROSTER = """dd7a495ea94f94247c4c6eeb3f82560b1ed4a8914a3e133d1a3269f03db17cc3
cc73b26afa04fc2ae6ff039e9c505bf0bdfedea840c87182d5e2008620a8cf9a
2a2308a466e24672b141a0acdeb8f4d959b958a42aea658b48ecec81b28ff0a4
837c84359075f32a6883109aeaca36f9726945feb2cd459b60189ac1ec45e620
7c9533148cb7eedda8dcb5001af39217fd4c2b15687ccaa4bfe1e93b2c34f9ce
186a99af5fb817bf87aac4a54fdae88c868ba8c3afda3d81c8e95397c91b7636
259b3c3b3eac745a324f007c915c91f65afaf7703b9275072d31e4e0b5e23b2c
dee59d3ccd9916d01de2b12b63c1a9dd99397c1108e449eaea2add0f602616d4
5a91121d4a296be4a7ddd5f609bf2f28ec93e9c5184928722e7e93782338099c
35bf4d3ccb74f717f7a27f5822e2afd81ca0e5d3e62690b4cfd49f955460a08f
ecf0a6a9450fcb9312e8698b8a070e03f6069cb5513e2dd122c5fbd0437906ab
f6ae1e57667047cfbeb82efba47808b3e29953e3af39876cb45e2335109dde8b
16a01298e7ed980157cae91825d61c2417a864b66d80536163674233631a8cf1
1d45d0f676cd2a412893ef3605c6bf0760225fb26722764d9a83b4d719eb5114
52a2b23e4fc24a29b59290188eaa3a5c16cec701af2dd4c24d2ff954cbd5484a
befe494fa584468c3262f41ce257d3bfa48e8e6587cfb82033c434bc1563be0c
206c63cd1f9a09ec9b69130d1c06d00d637498b88d3ea1eacc48eb0ac98f0e41
b7d6159e7f7257266df8283e9be0dad7d80f822b8d64ac76832651372681d852
e70f85b75646c4156dd0a14552fae6cfb0fe644128fe2cdb141d824c2f834ba9
1a082584bc3286452d9fdcbcc2e49d15e43f6669355b95253f66717bbcb4d1d0
01cef948f438cccdc45fceee1ffe71c15ea64a5da5e5ec3aef9313ab8000b697
1818f72ec00810a0288337da6bf850fff2386ebc5cc741f32836421f4f531697
3f165b05a4c7a2c9e253cfaf0bc6d9a2b7877474ffcaf4c38dbb0ad1117b0503
1604a9d8cfc218031c78f31123a89a0a27f4dce6c21d7098ae55b151e9093c5a""".split()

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
    if [r["genome_id"] for r in selected]!=ROSTER or len(report["rejected"])!=7:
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
