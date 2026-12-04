"""Source-bound native performance package, desktop timing and extraction witnesses."""
from __future__ import annotations
import argparse
import ctypes as C
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import wave
import zipfile

ROOT = Path(__file__).resolve().parents[1]
HERE = Path(__file__).resolve().parent
SUFFIX = ".exe" if os.name == "nt" else ""
LIB = ".dll" if os.name == "nt" else ".so"
ON, OFF, SUSTAIN, GAIN, PAN, VOICE_GAIN, VOICE_PAN, PANIC = range(1, 9)

def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()

def json_file(path, data):
    Path(path).write_text(json.dumps(data, indent=2, sort_keys=True, allow_nan=False)+"\n", encoding="utf-8")

def command(args, cwd=None):
    return subprocess.run(list(map(str,args)), cwd=cwd, check=True, capture_output=True, text=True, timeout=180).stdout

class Native:
    def __init__(self, path):
        self.lib = C.CDLL(str(Path(path).resolve()))
        for name, result, args in (
            ("er_abi", C.c_uint, []), ("er_rate", C.c_uint, []),
            ("er_genome", C.c_char_p, []), ("er_voice_bytes", C.c_size_t, []),
            ("er_create", C.c_void_p, [C.c_uint,C.c_uint]),
            ("er_destroy", None, [C.c_void_p]), ("er_reset", None, [C.c_void_p]),
            ("er_active", C.c_uint, [C.c_void_p]), ("er_steals", C.c_uint64, [C.c_void_p]),
            ("er_frame", C.c_uint64, [C.c_void_p]),
            ("er_enqueue", C.c_int, [C.c_void_p,C.c_uint,C.c_uint,C.c_uint32,C.c_double,C.c_double]),
            ("er_process", C.c_int, [C.c_void_p,C.POINTER(C.c_float),C.c_size_t])):
            f=getattr(self.lib,name);f.restype=result;f.argtypes=args
        assert self.lib.er_abi()==1
        self.rate=self.lib.er_rate()
        self.id=self.lib.er_genome().decode("ascii")
        self.buffer=(C.c_float*2048)()
    def create(self, voices, release=350):
        p=self.lib.er_create(voices,release)
        if not p: raise RuntimeError("native state allocation rejected")
        return p
    def event(self,p,delay,kind,id=0,pitch=0,value=0):
        result=self.lib.er_enqueue(p,delay,kind,id,pitch,value)
        if result: raise RuntimeError(f"native event rejected: {result}")
    def render(self,p,n):
        result=self.lib.er_process(p,self.buffer,n)
        if result: raise RuntimeError(f"native DSP failed: {result}")
    def smoke(self):
        p=self.create(2,20)
        try:
            self.event(p,0,ON,1,220,.8)
            self.event(p,17,ON,2,330,.6)
            self.event(p,511,PANIC)
            self.render(p,1024)
            assert all(math.isfinite(x) and abs(x)<=1 for x in self.buffer)
            assert not any(self.buffer[1022:]) and self.lib.er_active(p)==0
            return {"genome_id":self.id,"sample_rate":self.rate,"state_bytes":self.lib.er_voice_bytes(),"smoke":"PASS"}
        finally:self.lib.er_destroy(p)

def probe(path, wavpath):
    native=Native(path)
    report=native.smoke()
    rate=native.rate
    timings=[]
    for voices in (1,4,8,16):
        for block in (32,128,512,1024):
            p=native.create(voices)
            try:
                for i in range(voices):native.event(p,0,ON,i,110*2**(i/12),.65)
                native.render(p,block) # excludes note initialization from steady-state timing
                assert native.lib.er_active(p)==voices
                frames=0;times=[];blocks=max(8,math.ceil(rate*.25/block))
                for _ in range(blocks):
                    start=time.perf_counter_ns()
                    native.render(p,block)
                    times.append((time.perf_counter_ns()-start)*1e-9)
                    frames+=block
                seconds=sum(times);ordered=sorted(times)
                timings.append({"voices":voices,"block":block,"frames":frames,
                  "wall_seconds":seconds,"audio_seconds":frames/rate,"realtime_factor":frames/rate/seconds,
                  "p99_block_wall_s":ordered[math.ceil(.99*len(ordered))-1],"max_block_wall_s":ordered[-1],
                  "deadline_s":block/rate,"blocks":blocks})
            finally:native.lib.er_destroy(p)
    p=native.create(8)
    total=int(3.0*rate);peak=0.;energy=0.;frames=0
    try:
        # Scheduled, actual native stereo audition: overlapping triads, pan and
        # gain gestures, release tails. This is not a reference-engine WAV.
        for i,n in enumerate((48,55,60,52,57,64)):
            t=int((0.08*i if i<3 else 0.9+0.08*(i-3))*rate)
            native.event(p,t,ON,i,440*2**((n-69)/12),.85)
        native.event(p,int(1.3*rate),GAIN,value=.7)
        native.event(p,int(1.45*rate),VOICE_PAN,id=3,value=-.7)
        native.event(p,int(1.5*rate),VOICE_PAN,id=4,value=.7)
        for i in range(6):native.event(p,int((1.6+i*.1)*rate),OFF,i)
        with wave.open(str(wavpath),"wb") as f:
            f.setnchannels(2);f.setsampwidth(2);f.setframerate(rate)
            while frames<total:
                n=min(512,total-frames);native.render(p,n)
                a=native.buffer[:2*n]
                assert all(math.isfinite(x) and abs(x)<=1 for x in a)
                peak=max(peak,max(map(abs,a)));energy+=sum(x*x for x in a)
                f.writeframesraw(struct.pack("<"+"h"*len(a),*(round(x*32767) for x in a)))
                frames+=n
        assert native.lib.er_active(p)==0
    finally:native.lib.er_destroy(p)
    report.update({"timing_scope":"desktop ctypes call wall clock, steady state; not device or embedded timing",
                   "timings":timings,"audition_peak":peak,"audition_rms":math.sqrt(energy/(2*total)),
                   "audition_sha256":sha(wavpath),"audition_frames":total})
    return report

def build(args):
    from native_compiler.compiler import export
    source=command(["git","rev-parse","HEAD"],cwd=ROOT).strip()
    if args.source_sha and source!=args.source_sha:raise ValueError("source mismatch")
    out=args.out.resolve();out.mkdir(parents=True,exist_ok=True)
    bundle=out/"bundle";bundle.mkdir()
    for name in ("runtime.h","runtime.c","contract.c","README.md","qualify.py"):
        shutil.copyfile(HERE/name,bundle/name)
    report={"schema":"ecosound.performance-qualification.v1","source_sha":source,
            "host":platform.platform(),"compiler":command([args.cc,"--version"]).splitlines()[0],
            "sanitizers":args.sanitize,"rows":[]}
    flags=["-std=c11","-O2","-ffp-contract=off","-fno-fast-math","-Wall","-Wextra"]
    original=sorted((ROOT/"archive/genomes").glob("*.json"))
    assert len(original)==8
    genomes=[(g.stem,g,ROOT/"archive/instruments"/g.name) for g in original]
    if args.discovery_dir:
        from native_runtime.population import load_population,verify_at_rate
        discovered,discovery_report=load_population(args.discovery_dir)
        genomes.extend(discovered)
        json_file(bundle/"discovery.json",discovery_report)
    count_expected=2*len(genomes)
    assert len({stem for stem,_,_ in genomes})==len(genomes)
    report["instrument_count"]=len(genomes)
    report["discovered_count"]=len(genomes)-8
    for rate in (44100,48000):
        bank=bundle/"bank"/str(rate);bank.mkdir(parents=True)
        for stem,g,name_record in genomes:
            dest=bundle/"exports"/str(rate)/stem;dest.mkdir(parents=True)
            meta=export(g,dest,rate)
            lib=bank/(stem+LIB)
            cmd=[args.cc,*flags,"-DER_SHARED","-shared"]
            if os.name!="nt":cmd.append("-fPIC")
            command([*cmd,"-I",dest,HERE/"runtime.c","-lm","-o",lib])
            with tempfile.TemporaryDirectory(prefix="ECOsound runtime check ") as temp:
                exe=Path(temp)/("contract"+SUFFIX)
                sanitizer=["-g","-fsanitize=address,undefined","-fno-omit-frame-pointer"] if args.sanitize else []
                command([args.cc,*flags,*sanitizer,"-I",dest,HERE/"contract.c","-lm","-o",exe])
                contract=command([exe]).strip()
            wav=bundle/"auditions"/str(rate)/(stem+".wav");wav.parent.mkdir(parents=True,exist_ok=True)
            row=json.loads(command([sys.executable,HERE/"qualify.py","--probe",lib,"--wav",wav]))
            assert row["genome_id"]==meta["genome_id"] and row["sample_rate"]==rate
            row.update({"instrument":stem,"contract":contract,"library_sha256":sha(lib),
                        "native_state_bytes":row["state_bytes"],"library_bytes":lib.stat().st_size})
            manifest=json.loads((dest/"manifest.json").read_text(encoding="utf-8"))
            manifest["performance_runtime"]={"abi":1,"library":lib.relative_to(bundle).as_posix(),
              "library_sha256":row["library_sha256"],"voice_state_bytes":row["state_bytes"],"source_sha":source}
            json_file(dest/"manifest.json",manifest)
            shutil.copyfile(name_record,dest/"lineage.json")
            record=json.loads(name_record.read_text(encoding="utf-8"))
            discovered_specimen=g not in original
            display=record["name"]+(" ["+stem[4:10]+"]" if discovered_specimen else "")
            lib.with_suffix(".txt").write_text(display+"\n",encoding="utf-8")
            if discovered_specimen:
                row["heldout_waveforms"]=verify_at_rate(args.cc,dest,g,rate)
            report["rows"].append(row)
            print(rate,stem,contract,flush=True)
    # Optional native Windows studio. GUI/device playback is not qualified by
    # headless extraction; --self-test executes all bank DLLs without a device.
    studio=HERE/"studio_win.c"
    if os.name=="nt" and studio.is_file():
        command([args.cc,*flags,studio,"-mwindows","-lwinmm","-lcomctl32","-lgdi32","-lshell32","-o",bundle/"ECOsound-Studio.exe"])
        shutil.copyfile(studio,bundle/studio.name)
        shutil.copyfile(HERE/"STUDIO.md",bundle/"STUDIO.md")
        report["studio_build"]="PASS"
    else:report["studio_build"]="NOT_RUN"
    report["device_playback"]="NOT_RUN"
    report["embedded_hardware"]="NOT_RUN"
    json_file(bundle/"qualification.json",report)
    checks={p.relative_to(bundle).as_posix():sha(p) for p in sorted(bundle.rglob("*")) if p.is_file()}
    json_file(bundle/"SHA256SUMS.json",checks)
    package=out/"ECOSOUND-Evolved-Instrument-Runtime-002.zip"
    with zipfile.ZipFile(package,"w",zipfile.ZIP_DEFLATED) as z:
        for p in sorted(bundle.rglob("*")):
            if p.is_file():z.write(p,p.relative_to(bundle).as_posix())
    count=0
    with tempfile.TemporaryDirectory(prefix="ECOsound extracted runtime ") as temp:
        temp=Path(temp);extracted=temp/"owner package";cwd=temp/"other cwd";cwd.mkdir()
        with zipfile.ZipFile(package) as z:z.extractall(extracted)
        actual={p.relative_to(extracted).as_posix():sha(p) for p in extracted.rglob("*") if p.is_file() and p.name!="SHA256SUMS.json"}
        assert actual==checks
        for lib in sorted((extracted/"bank").rglob("*"+LIB)):
            witness=json.loads(command([sys.executable,extracted/"qualify.py","--smoke",lib],cwd=cwd))
            assert witness["smoke"]=="PASS";count+=1
        if (extracted/"ECOsound-Studio.exe").exists():
            command([extracted/"ECOsound-Studio.exe","--self-test-expanded" if args.discovery_dir else "--self-test"],cwd=cwd)
            report["studio_extracted_self_test"]="PASS"
    assert count==count_expected
    report.update({"extracted_native_executions":count,"zip_sha256":sha(package),"verified_files":len(checks)})
    json_file(out/"qualification.json",report)
    shutil.rmtree(bundle)
    return report

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out",type=Path);p.add_argument("--cc",default="gcc")
    p.add_argument("--source-sha");p.add_argument("--sanitize",action="store_true")
    p.add_argument("--discovery-dir",type=Path,help="verified 24-instrument discovery output; expands the bank to 32")
    p.add_argument("--smoke",type=Path);p.add_argument("--probe",type=Path);p.add_argument("--wav",type=Path)
    a=p.parse_args()
    if a.smoke:print(json.dumps(Native(a.smoke).smoke()))
    elif a.probe:print(json.dumps(probe(a.probe,a.wav)))
    elif a.out:build(a)
    else:p.error("--out, --smoke or --probe required")

if __name__=="__main__":main()
