"""Build, execute, compare and package the pinned GENESIS native population.

Run from the repository root: python -m native_compiler.qualify --cc gcc --out dist/native
The audit is intentionally against the original Python engine at oversample=1.
"""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
import wave
import numpy as np
from ecosound.audio import PHRASE_NOTES, pcm16, write_wav
from ecosound.dsp import RenderConfig, render
from ecosound.genome import NODE_SPECS, SCHEMA_VERSION, make_node
from .compiler import CompileError, compile_genome, digest, export, json_bytes, FOUNDATION, DEFERRED

ROOT=Path(__file__).resolve().parent.parent
TOL=1e-6
SUFFIX=".exe" if os.name=="nt" else ""

def command(args,cwd=None,env=None):
    result=subprocess.run([str(a) for a in args],cwd=cwd,env=env,check=True,
                          stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,timeout=180)
    return result.stdout

def raw_native(exe,prefix,config,block,cwd=None):
    receipt=json.loads(command([exe,prefix,config.pitch,config.velocity,config.duration,config.gate,block],cwd=cwd))
    path=Path(str(prefix)+".f64")
    raw=np.fromfile(path,dtype=np.float64);path.unlink()
    with wave.open(str(prefix)+".wav","rb") as f:
        assert f.getframerate()==config.sample_rate and f.getnchannels()==1 and f.getsampwidth()==2
        actual=np.frombuffer(f.readframes(f.getnframes()),dtype="<i2")
    assert np.array_equal(actual,pcm16(raw)), "WAV encoding disagrees with native PCM"
    return raw,receipt

def compare(native,reference):
    assert native.shape==reference.shape and np.isfinite(native).all()
    error=native-reference
    return {"max_abs_error":float(np.max(np.abs(error))),
            "rmse":float(np.sqrt(np.mean(error*error))),
            "native_rms":float(np.sqrt(np.mean(native*native))),
            "reference_rms":float(np.sqrt(np.mean(reference*reference))),
            "pcm16_max_lsb":int(np.max(np.abs(pcm16(native).astype(int)-pcm16(reference).astype(int)))),
            "frames":len(native),"pass":bool(np.max(np.abs(error))<=TOL)}

def fixtures():
    def graph(nodes):
        return {"schema":SCHEMA_VERSION,"nodes":nodes,"output":len(nodes)-1,"gain":0.35,"seed":1}
    return {
        "highpass-modulated-delay":graph([make_node("saw"),make_node("lfo"),make_node("delay",[0,1]),make_node("highpass",[2])]),
        "tuned-comb-impulse":graph([make_node("impulse",params={"rate":80,"width":32}),make_node("comb",[0],{"tuned":1,"feedback":-0.97})]),
        "pulse-through-zero":graph([make_node("pulse"),make_node("fm",[0],{"index":16}),make_node("pm",[1],{"index":3})]),
    }

def rejection_checks():
    cases=[
        ("noise",{"schema":SCHEMA_VERSION,"nodes":[make_node("noise")],"output":0}),
        ("hold",{"schema":SCHEMA_VERSION,"nodes":[make_node("hold")],"output":0}),
        ("modulated triangle",{"schema":SCHEMA_VERSION,"nodes":[make_node("lfo"),make_node("triangle",[0],{"fm":1})],"output":1}),
        ("invalid input",{"schema":SCHEMA_VERSION,"nodes":[make_node("scale",[0])],"output":0}),
        ("invalid op",{"schema":SCHEMA_VERSION,"nodes":[{"op":"invalid","inputs":[],"params":{}}],"output":0}),
        ("nonfinite",{"schema":SCHEMA_VERSION,"nodes":[{"op":"sine","inputs":[],"params":{"ratio":float("nan")}}],"output":0}),
    ]
    results=[]
    for label,g in cases:
        try:compile_genome(g)
        except ValueError as e:results.append({"fixture":label,"rejected":True,"reason":str(e)})
        else:raise AssertionError(f"unexpected acceptance: {label}")
    return results

def build(cc,source,exe,extra=(),sanitize=False):
    flags=["-std=c11","-O2","-ffp-contract=off","-fno-fast-math","-Wall","-Wextra"]
    if sanitize:flags+=["-g","-fsanitize=address,undefined","-fno-omit-frame-pointer"]
    return command([cc,*flags,*extra,source,"-lm","-o",exe])

def one(genome_path,dest,cc,sample_rate,source_revision,sanitize,phrase=True):
    dest.mkdir(parents=True,exist_ok=True)
    manifest=export(genome_path,dest,sample_rate)
    original=json.loads(genome_path.read_text(encoding="utf-8"))
    _,ir,source,repeated=compile_genome(original,sample_rate)
    assert (dest/"instrument.c").read_bytes()==source.encode()
    assert repeated["generated_source_sha256"]==manifest["generated_source_sha256"]
    exe=(dest/("audition"+SUFFIX)).resolve()
    started=time.perf_counter()
    build(cc,dest/"instrument.c",exe,["-DECO_RUNNER"],sanitize=sanitize)
    compile_time=time.perf_counter()-started
    lifecycle=(dest/("lifecycle-check"+SUFFIX)).resolve()
    build(cc,ROOT/"native_compiler/lifecycle.c",lifecycle,["-I",str(dest.resolve())],sanitize=sanitize)
    lifecycle_receipt=command([lifecycle]).strip()
    lifecycle.unlink()
    desc=json.loads(command([exe,"--describe"]))
    assert desc["genome_id"]==manifest["genome_id"] and desc["sample_rate"]==sample_rate
    assert desc["state_bytes"]>=manifest["ring_bytes"]
    configs=PHRASE_NOTES if phrase else (PHRASE_NOTES[1],)
    comparisons=[];native_phrase=[];python_phrase=[]
    with tempfile.TemporaryDirectory(prefix="ecosound compare ") as work:
        work=Path(work)
        for index,(pitch,duration,gate,velocity) in enumerate(configs):
            config=RenderConfig(sample_rate=sample_rate,pitch=pitch,duration=duration,gate=gate,velocity=velocity,oversample=1)
            start=time.perf_counter();ref=render(original,config);ref_seconds=time.perf_counter()-start
            prefix=work/f"note {index}"
            native,receipt=raw_native(exe,prefix,config,128,cwd=work)
            comparison=compare(native,ref.samples)
            comparisons.append({"config":config.to_dict(),**comparison,**receipt,"reference_wall_seconds":ref_seconds})
            if index==0:
                shutil.copyfile(str(prefix)+".wav",dest/"native.wav")
                write_wav(dest/"reference.wav",ref.samples,sample_rate)
                for block in (1,16,32,64,256,512,1024):
                    other,_=raw_native(exe,work/f"partition {block}",config,block,cwd=work)
                    assert np.array_equal(other,native),f"block partition changed output: {block}"
            gap=np.zeros(round(sample_rate*0.08))
            native_phrase.extend((native,gap));python_phrase.extend((ref.samples,gap))
        write_wav(dest/"native-phrase.wav",np.concatenate(native_phrase),sample_rate)
        write_wav(dest/"reference-phrase.wav",np.concatenate(python_phrase),sample_rate)
    record_path=ROOT/"archive/instruments"/genome_path.name
    if record_path.exists() and genome_path.parent==ROOT/"archive/genomes":
        record=json.loads(record_path.read_text(encoding="utf-8"))
        assert record["genome_id"]==manifest["genome_id"]
        lineage={k:record[k] for k in ("name","id","genome_id","generation","candidate_id","campaign_id","parents","lineage","provenance") if k in record}
        (dest/"ancestry.json").write_bytes(json_bytes(lineage))
        manifest["name"]=record["name"]
    manifest.update({"checkout_revision":source_revision,"executable_sha256":digest(exe.read_bytes()),"executable_bytes":exe.stat().st_size,
                     "state_bytes":desc["state_bytes"],"state_alignment":desc["alignment"],"compile_seconds":compile_time,
                     "process_contract":{"max_block":1024,"output_scratch_bytes_at_max_block":8192,"heap_during_process":"none by design; not allocator-instrumented"},
                     "lifecycle":lifecycle_receipt,"max_abs_tolerance":TOL,"comparisons":comparisons,
                     "qualification":"PASS" if all(c["pass"] for c in comparisons) else "FAIL"})
    (dest/"manifest.json").write_bytes(json_bytes(manifest))
    return manifest

def package(bundle,output):
    checks={p.relative_to(bundle).as_posix():digest(p.read_bytes()) for p in sorted(bundle.rglob("*")) if p.is_file()}
    (bundle/"SHA256SUMS.json").write_bytes(json_bytes(checks))
    with zipfile.ZipFile(output,"w",zipfile.ZIP_DEFLATED) as z:
        for p in sorted(bundle.rglob("*")):
            if p.is_file():z.write(p,p.relative_to(bundle).as_posix())
    with tempfile.TemporaryDirectory(prefix="ECOsound extracted package ") as tmp:
        tmp=Path(tmp);extracted=tmp/"owner package";cwd=tmp/"unrelated directory";cwd.mkdir()
        with zipfile.ZipFile(output) as z:z.extractall(extracted)
        saved=json.loads((extracted/"SHA256SUMS.json").read_text())
        actual={p.relative_to(extracted).as_posix():digest(p.read_bytes()) for p in extracted.rglob("*") if p.is_file() and p.name!="SHA256SUMS.json"}
        assert saved==actual==checks
        count=0
        for manifest in sorted((extracted/"instruments").glob("*/manifest.json")):
            meta=json.loads(manifest.read_text())
            if meta.get("qualification")!="PASS":continue
            exe=manifest.parent/("audition"+SUFFIX)
            exe.chmod(0o755)
            assert digest(exe.read_bytes())==meta["executable_sha256"]
            desc=json.loads(command([exe,"--describe"],cwd=cwd))
            assert desc["genome_id"]==meta["genome_id"]
            config=RenderConfig(sample_rate=desc["sample_rate"],pitch=220,duration=.13,gate=.08,velocity=.6)
            raw,_=raw_native(exe,cwd/"native extracted",config,17,cwd=cwd)
            assert len(raw)==round(.13*desc["sample_rate"]) and np.isfinite(raw).all()
            count+=1
        assert count>0
    return {"zip_sha256":digest(output.read_bytes()),"verified_files":len(checks),"extracted_native_executions":count}

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--cc",default="gcc");p.add_argument("--out",type=Path,required=True)
    p.add_argument("--sanitize",action="store_true")
    p.add_argument("--source-sha",default=os.environ.get("ECOSOUND_SOURCE_SHA","unrecorded"))
    p.add_argument("--sample-rate",type=int,default=44100)
    a=p.parse_args()
    output=a.out.resolve();output.mkdir(parents=True,exist_ok=True)
    bundle=output/"bundle"
    if bundle.exists():raise ValueError("choose a fresh output directory")
    bundle.mkdir()
    shutil.copytree(ROOT/"native_compiler",bundle/"native_compiler",ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copytree(ROOT/"ecosound",bundle/"ecosound",ignore=shutil.ignore_patterns("__pycache__"))
    shutil.copyfile(ROOT/"requirements-qualified.txt",bundle/"requirements-qualified.txt")
    shutil.copyfile(ROOT/"native_compiler/START-HERE.md",bundle/"START-HERE.md")
    shutil.copyfile(ROOT/"native_compiler/NOTICE.md",bundle/"NOTICE.md")
    report={"foundation":FOUNDATION,"checkout_revision":a.source_sha,"host":platform.platform(),
            "machine":platform.machine(),"compiler":command([a.cc,"--version"]).splitlines()[0],
            "numpy":np.__version__,"sample_rate":a.sample_rate,"sanitizers":a.sanitize,
            "tolerance":TOL,"rejections":rejection_checks(),"population":[]}
    failure=False
    with tempfile.TemporaryDirectory(prefix="native fixtures ") as tmp:
        paths=sorted((ROOT/"archive/genomes").glob("*.json"))+sorted((ROOT/"examples").glob("*.json"))
        assert len([p for p in paths if p.parent==ROOT/"archive/genomes"])==8
        for name,g in fixtures().items():
            path=Path(tmp)/(name+".json");path.write_bytes(json_bytes(g));paths.append(path)
        for path in paths:
            dest=bundle/"instruments"/path.stem
            entry={"id":path.stem,"kind":"evolved" if path.parent==ROOT/"archive/genomes" else "reference"}
            try:
                meta=one(path,dest,a.cc,a.sample_rate,a.source_sha,a.sanitize)
                entry.update({"status":meta["qualification"],"name":meta.get("name",path.stem),
                              "state_bytes":meta["state_bytes"],"active_nodes":meta["active_nodes"],
                              "executable_bytes":meta["executable_bytes"],
                              "max_abs_error":max(c["max_abs_error"] for c in meta["comparisons"]),
                              "genome_id":meta["genome_id"]})
                failure|=meta["qualification"]!="PASS"
            except CompileError as exc:
                entry.update({"status":"UNSUPPORTED","reason":str(exc)})
                failure|=entry["kind"]=="evolved"
            except Exception as exc:
                entry.update({"status":"FAIL","reason":str(exc),"stderr":getattr(exc,"stderr",None)})
                failure=True
            print(json.dumps(entry),flush=True);report["population"].append(entry)
    report["operation_support"]={op:DEFERRED.get(op,"implemented for unmodulated triangle only" if op=="triangle" else "implemented; see per-genome evidence") for op in NODE_SPECS}
    report["all_evolved_pass"]=all(x["status"]=="PASS" for x in report["population"] if x["kind"]=="evolved")
    (bundle/"qualification.json").write_bytes(json_bytes(report))
    (output/"qualification.json").write_bytes(json_bytes(report))
    if failure:
        raise SystemExit("native comparison/build failure; see qualification.json; no admitted owner archive")
    zip_path=output/"ECOSOUND-Instrument-Compiler-001.zip"
    receipt=package(bundle,zip_path)
    (output/"package-verification.json").write_bytes(json_bytes(receipt))
    print(json.dumps(receipt,indent=2))

if __name__=="__main__":
    main()
