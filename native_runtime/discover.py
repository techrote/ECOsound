"""Matched discovery, independent held-out probes, native export admission."""
from __future__ import annotations
import argparse
from dataclasses import replace
import json
from pathlib import Path
import platform
import numpy as np
from ecosound.analysis import analyze
from ecosound.archive import diverse_order, instrument_name
from ecosound.dsp import RenderConfig, render
from ecosound.evolution import CampaignConfig, run_campaign, state_signature, DESCRIPTOR_KEYS
from ecosound.genome import active_node_indices
from ecosound.storage import source_manifest
from native_compiler.compiler import compile_genome, export
from native_compiler.qualify import build, compare, raw_native, SUFFIX

PROBES=((82.4069,.35,.4,.24),(146.832,.8,.7,.48),(293.665,.6,.95,.57),(659.255,.95,1.25,.8))

def save(path, data):
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary=path.with_name(path.name+".tmp")
    temporary.write_text(json.dumps(data,sort_keys=True,indent=2,allow_nan=False)+"\n",encoding="utf-8")
    temporary.replace(path)

def topology(g):
    active=active_node_indices(g);indices={n:i for i,n in enumerate(active)}
    return tuple((g["nodes"][n]["op"],tuple(indices[i] for i in g["nodes"][n]["inputs"])) for n in active)

def config(p):
    pitch,velocity,duration,gate=p
    return RenderConfig(sample_rate=44100,pitch=pitch,velocity=velocity,duration=duration,gate=gate,seed=0,oversample=1)

def heldout(row):
    probes=[]
    for p in PROBES:
        rc=config(p);result=render(row["genome"],rc);a=analyze(result.samples,rc.sample_rate);d=result.diagnostics
        if (not a["viable"] or a["metrics"]["ac_rms"]<1e-4 or d["limited_fraction"]>.25 or
            d["node_guarded_fraction"]>.01 or a["metrics"]["clipping_ratio"]>.01):
            raise ValueError(f"held-out viability or limiting gate: {a['reasons']}; pitch={p[0]}")
        probes.append({"config":rc.to_dict(),"analysis":a,"diagnostics":d,"audio_sha256":result.audio_hash})
    return {k:float(np.mean([p["analysis"]["descriptors"][k] for p in probes])) for k in DESCRIPTOR_KEYS},probes

def run(out,budget,seed,cc,resume=False):
    out=Path(out).resolve();out.mkdir(parents=True,exist_ok=resume)
    candidates={};rejected=[];summaries={}
    for mode in ("random","novelty","map_elites"):
        c=CampaignConfig(name=f"runtime-{mode}",seed=seed,evaluations=budget,mode=mode,
            sample_rate=16000,duration=.55,probe_pitches=(110.,220.,440.,880.),
            probe_velocities=(.35,.7,.95,.55),batch_size=8,checkpoint_every=64,workers=1)
        folder=out/"campaigns"/mode
        if mode=="map_elites":
            if not (folder/"checkpoint.json").exists():run_campaign(replace(c,evaluations=budget//2),folder)
            state=run_campaign(c,folder,resume=True)
            fresh_folder=out/"campaigns"/"map_elites_fresh"
            fresh=run_campaign(c,fresh_folder,resume=(fresh_folder/"checkpoint.json").exists())
            if state_signature(state)!=state_signature(fresh):raise AssertionError("resumed search state diverged")
        else:state=run_campaign(c,folder,resume=(folder/"checkpoint.json").exists())
        summaries[mode]=state.summary
        print(mode,state.summary["occupied_cells"],state.summary["qd_score"],flush=True)
        if mode=="random":continue
        for line in (folder/"lineage.jsonl").read_text(encoding="utf-8").splitlines():
            row=json.loads(line);g=row["genome"];gid=row["genome_id"]
            if not row["viable"] or row["generation"]<1 or row["quality"]<.45 or len(active_node_indices(g))<3:continue
            if gid not in candidates or row["quality"]>candidates[gid]["quality"]:candidates[gid]=row
    report_path=out/"report.json"
    if resume and report_path.exists():
        prior=json.loads(report_path.read_text(encoding="utf-8"))
        if prior["seed"]!=seed or prior["budget_per_mode"]!=budget or prior["source_manifest"]!=source_manifest():raise ValueError("discovery resume identity mismatch")
        selected=prior["selected"];rejected=prior["rejected"]
    else:selected=[]
    attempted={r["genome_id"] for r in selected+rejected}
    used={tuple((op,tuple(inputs)) for op,inputs in r["topology"]) for r in selected}
    vectors=[np.array([r["descriptors"][k] for k in DESCRIPTOR_KEYS]) for r in selected]
    def checkpoint():
        report={"schema":"ecosound.discovery-runtime.v1","host":platform.platform(),"source_manifest":source_manifest(),"seed":seed,
          "budget_per_mode":budget,"matched_modes":summaries,"map_elites_resumption":"PASS","unique_descendant_pool":len(candidates),
          "selected":selected,"rejected":rejected,"human_listened":False,"selection_complete":len(selected)==24,
          "scope":"search diversity prioritization, held-out finite probes, default float64 native profile; no device timing"}
        save(report_path,report);return report
    checkpoint()
    for row in diverse_order(list(candidates.values())):
        if len(selected)==24:break
        gid=row["genome_id"]
        if gid in attempted:continue
        g=row["genome"];top=topology(g)
        try:
            if top in used:raise ValueError("topology redundancy")
            compile_genome(g,44100);compile_genome(g,48000)
            descriptors,probes=heldout(row)
            v=np.array([descriptors[k] for k in DESCRIPTOR_KEYS])
            if vectors and min(np.linalg.norm(v-x) for x in vectors)<.075:raise ValueError("acoustic descriptor redundancy")
            dest=out/"instruments"/("eco-"+gid[:12]);dest.mkdir(parents=True,exist_ok=True)
            save(dest/"input.json",g);export(dest/"input.json",dest,44100)
            exe=dest/("audition"+SUFFIX);build(cc,dest/"instrument.c",exe,["-DECO_RUNNER"])
            matches=[]
            for i,p in enumerate(PROBES):
                rc=config(p);native,_=raw_native(exe,dest/f"probe-{i+1}",rc,128,cwd=dest)
                m=compare(native,render(g,rc).samples)
                if not m["pass"]:raise ValueError(f"native waveform mismatch {m}")
                matches.append(m)
            record={"name":instrument_name(row),"genome_id":gid,"candidate_id":row["id"],"campaign_id":row["campaign_id"],
                "generation":row["generation"],"parents":row["parents"],"quality":row["quality"],
                "descriptors":descriptors,"topology":top,"heldout":probes,"native_matches":matches,
                "source_manifest":source_manifest(),"human_listened":False}
            save(dest/"qualification.json",record)
            selected.append({k:record[k] for k in ("name","genome_id","candidate_id","campaign_id","generation","parents","quality","descriptors","topology")}|{"max_abs_error":max(m["max_abs_error"] for m in matches),"pcm16_max_lsb":max(m["pcm16_max_lsb"] for m in matches)})
            used.add(top);vectors.append(v);print("accepted",len(selected),record["name"],flush=True)
        except Exception as e:
            rejected.append({"genome_id":gid,"candidate_id":row["id"],"reason":f"{type(e).__name__}: {e}"})
        checkpoint()
    report=checkpoint()
    print("selected",len(selected),"rejected",len(rejected),flush=True)
    return report

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--out",type=Path,required=True)
    p.add_argument("--budget",type=int,default=256);p.add_argument("--seed",type=int,default=20261204);p.add_argument("--cc",default="gcc");p.add_argument("--resume",action="store_true")
    a=p.parse_args()
    if not 16<=a.budget<=4096:p.error("budget must be 16..4096")
    run(a.out,a.budget,a.seed,a.cc,a.resume)
if __name__=="__main__":main()
