"""Pinned GENESIS graph -> inspectable AOT C11. No dynamic code from genome data."""
from __future__ import annotations
import argparse
import hashlib
import json
import math
from pathlib import Path
from ecosound.genome import NODE_SPECS, active_node_indices, genome_id, normalize_genome

VERSION = "ecosound-native-0.1"
FOUNDATION = "13a386710aa828759f0e0942ec7f586ad036651a"
TEMPLATE = Path(__file__).with_name("runtime.c")
DEFERRED = {"noise": "NumPy SeedSequence/PCG64 parity not implemented",
            "hold": "NumPy SeedSequence/PCG64 parity not implemented"}

class CompileError(ValueError):
    pass

def digest(data):
    return hashlib.sha256(data).hexdigest()

def json_bytes(obj):
    return (json.dumps(obj, sort_keys=True, indent=2, allow_nan=False) + "\n").encode()

def literal(x):
    # Only values validated by the reference genome schema can reach C.
    value = repr(float(x))
    return f"({value})" if value.startswith("-") else value

def compile_genome(genome, sample_rate=44100, *, stochastic_seed=None):
    if stochastic_seed is not None and (isinstance(stochastic_seed, bool) or
            not isinstance(stochastic_seed, int) or not 0 <= stochastic_seed < 2**63):
        raise CompileError("stochastic_seed must be None or integer 0..2**63-1")
    rng_nodes = {}
    np = None
    if stochastic_seed is not None:
        import numpy as np
    if isinstance(sample_rate, bool) or not isinstance(sample_rate, int) or not 8000 <= sample_rate <= 96000:
        raise CompileError("sample_rate must be integer 8000..96000")
    g = normalize_genome(genome)
    active = active_node_indices(g)
    init, tick, rings, nodes = [], [], [], []
    ring_bytes = 0
    for i in active:
        node = g["nodes"][i]
        op, p, inputs = node["op"], node["params"], node["inputs"]
        if op in DEFERRED and stochastic_seed is None:
            raise CompileError(f"node {i} {op}: {DEFERRED[op]}")
        if op == "triangle" and inputs and p["fm"] != 0:
            raise CompileError(f"node {i} triangle: reference selects harmonics from whole-note maximum modulation")
        q = {k:literal(v) for k,v in p.items()}
        a,b = ([f"v{j}" for j in inputs]+["0.0","0.0"])[:2]
        n = f"(&s->n[{i}])"
        pre = f"s->n[{i}]."
        get = q.__getitem__
        state = []
        def alloc(cap, suffix=""):
            nonlocal ring_bytes
            name=f"r{i}{suffix}"
            rings.append(f"    double {name}[{cap}];")
            ring_bytes += cap*8
            state.append({"buffer":name,"samples":cap})
            return "s->"+name
        if op in ("noise", "hold"):
            # Exact initial state from NumPy SeedSequence at compilation. The
            # standalone runtime implements the PCG64 recurrence in portable C11.
            rng = np.random.PCG64(np.random.SeedSequence([g["seed"], stochastic_seed, i, int(p["seed_offset"])]))
            seed_state = rng.state["state"]
            mask = (1 << 64) - 1
            for field, val in (("rng_lo", seed_state["state"] & mask),
                               ("rng_hi", seed_state["state"] >> 64),
                               ("rng_inc_lo", seed_state["inc"] & mask),
                               ("rng_inc_hi", seed_state["inc"] >> 64)):
                init.append(f"    {pre}{field}=UINT64_C(0x{val:016x});")
            rng_nodes[i] = {"state": f"{seed_state['state']:032x}", "increment": f"{seed_state['inc']:032x}"}
            if op == "noise":
                expr=f"pcg_noise({n},{get('color')})"
            else:
                init.append(f"    {pre}hold=pcg_uniform({n});")
                if p["smooth"] > 0:
                    init.append(f"    {pre}a1=exp(-2*ECO_PI*{get('rate')}/(fmax({get('smooth')},0.001)*3*ECO_SR));{pre}c0=1-{pre}a1;")
                expr=f"pcg_hold({n},t,{get('rate')},{int(p['smooth']>0)})"
        elif op in ("sine","triangle","saw","pulse","fm"):
            moving = int(bool(inputs) and (p.get("index",p.get("fm",0)) != 0))
            depth = get("index") if op=="fm" else get("fm")
            detune = "1.0" if op=="fm" else f"pow(2.0,{get('detune')}/1200)"
            init.append(f"    {pre}c0=s->pitch*{get('ratio')}*{detune};")
            wave={"sine":0,"fm":0,"saw":1,"pulse":2,"triangle":3}[op]
            expr=f"osc({n},i,{pre}c0,{a},{depth},{get('phase')},{moving},{int(op=='fm')},{wave},{q.get('width','0.5')})"
        elif op=="pm":
            init.append(f"    {pre}c0=clip(s->pitch*{get('ratio')},0,0.45*ECO_SR)/ECO_SR;")
            expr=f"sin(2*ECO_PI*frac((double)i*{pre}c0+{get('phase')})+{get('index')}*{a})"
        elif op=="impulse":
            expr=f"impulse({n},i,{get('rate')},{int(p['width'])})"
        elif op=="lfo":
            expr=f"sin(2*ECO_PI*({get('rate')}*t+{get('phase')}))"
        elif op=="chaos":
            init.append(f"    {pre}hold={get('initial')}; for(int j=0;j<33;j++) {pre}hold=({get('r')}*{pre}hold)*(1-{pre}hold);")
            expr=f"chaos({n},t,{get('rate')},{get('r')})"
        elif op=="env":
            expr=f"envelope(t,s->gate,{get('attack')},{get('decay')},{get('sustain')},{get('release')},{get('curve')})"
        elif op=="decay":
            expr=f"exp(-log(1000.0)*pow(t/{get('time')},{get('curve')}))"
        elif op in ("add","mix"):
            expr=f"(1-{get('balance')})*{a}+{get('balance')}*({'-' if p.get('invert',0) else ''}{b})"
        elif op=="mul":
            expr=f"{a}*((1-{get('depth')})+{get('depth')}*({get('bias')}+(1-{get('bias')})*{b}))"
        elif op=="fold":
            expr=f"1-fabs(4*frac(({get('drive')}*{a}+{get('bias')}+1)/4)-2)"
        elif op=="drive":
            expr=f"tanh({get('drive')}*{a}+{get('bias')})"
        elif op=="quantize":
            steps=literal(p["levels"]-1)
            expr=f"(1-{get('mix')})*{a}+{get('mix')}*(2*nearbyint((clip({a},-1,1)+1)*0.5*{steps})/{steps}-1)"
        elif op=="rectify":
            expr=f"(1-{get('amount')})*{a}+{get('amount')}*fabs({a})"
        elif op=="scale":
            expr=f"{a}*{get('gain')}+{get('bias')}"
        elif op in ("lowpass","highpass","bandpass"):
            mode=("lowpass","highpass","bandpass").index(op)
            init.append(f"    filter_init({n},{get('cutoff')}*pow(s->pitch/220,{get('keytrack')}),{get('q')},{mode});")
            expr=f"biquad({n},{a})"
        elif op=="slew":
            init.append(f"    {pre}a1=exp(-2*ECO_PI*fmin({get('cutoff')},0.45*ECO_SR)/ECO_SR);{pre}c0=1-{pre}a1;")
            expr=f"slew({n},{a})"
        elif op=="resonator":
            init.append(f"    resonator_init({n},s->pitch*{get('ratio')},{get('decay')});")
            expr=f"(1-{get('mix')})*{a}+{get('mix')}*biquad({n},{a})"
        elif op=="delay":
            seconds=p["time"]+(32*p["depth"] if len(inputs)==2 else 0)
            cap=math.ceil(min(0.5,max(1/sample_rate,seconds))*sample_rate)+2
            ring=alloc(cap)
            expr=f"(1-{get('mix')})*{a}+{get('mix')}*delay_sample({ring},{cap},i,{a},{get('time')}+{get('depth')}*{b})"
        elif op in ("comb","allpass"):
            tuned=op=="comb" and p["tuned"]
            max_seconds=1/(16*p["ratio"]) if tuned else p["time"]
            cap=max(1,math.ceil(max_seconds*sample_rate)+1)
            ring=alloc(cap)
            seconds=f"1/(s->pitch*{get('ratio')})" if tuned else get("time")
            init.append(f"    {pre}len=(size_t)fmax(1,nearbyint(({seconds})*ECO_SR)); if({pre}len>{cap})return -1;")
            if op=="comb":
                expr=f"(1-{get('mix')})*{a}+{get('mix')}*(comb_sample({ring},{pre}len,i,{a},{get('feedback')})*(1-fabs({get('feedback')})))"
            else:
                ring_y=alloc(cap,"y")
                expr=f"allpass_sample({ring},{ring_y},{pre}len,i,{a},{get('feedback')})"
        else:
            raise CompileError(f"node {i} {op}: no native lowering")
        tick.append(f"    double v{i}={expr}; if(!isfinite(v{i}))return -2; v{i}=clip(v{i},-32,32);")
        nodes.append({"source_index":i,"op":op,"inputs":inputs,"parameters":p,"delay_state":state,
                      "rate":"audio","numeric_type":"float64"})
    # Bound persistent storage even at the highest supported sample rate.
    if ring_bytes > 16*1024*1024:
        raise CompileError("delay state exceeds 16 MiB profile")
    ir={"schema":"ecosound.native.ir.v1","genome_id":genome_id(g),"sample_rate":sample_rate,
        "nodes":nodes,"output":g["output"],"gain":g["gain"],
        "controls":{"pitch_hz":[16,8000],"velocity":[0,1],"gate":"seconds or note_off"},
        "ring_bytes":ring_bytes,"backend":"C11 float64, no fast math"}
    if stochastic_seed is not None:
        ir["stochastic"]={"algorithm":"NumPy PCG64 XSL RR 128/64",
            "render_seed":stochastic_seed,"numpy_version":np.__version__,
            "initial_states":rng_nodes,
            "contract":"fixed render seed at compile time; exact per-note reset"}
    replacements={"SR":str(sample_rate),"NODES":str(len(g["nodes"])),"ID":ir["genome_id"],
                  "RINGS":"\n".join(rings),"INIT":"\n".join(init),"TICK":"\n".join(tick),
                  "OUTPUT":str(g["output"]),"GAIN":literal(g["gain"])}
    source=TEMPLATE.read_text(encoding="utf-8")
    for key,val in replacements.items():
        source=source.replace("@"+key+"@",val)
    if rng_nodes:
        source=source.replace("uint64_t last,next,event;",
            "uint64_t last,next,event,rng_lo,rng_hi,rng_inc_lo,rng_inc_hi;")
        helper=Path(__file__).with_name("pcg64.c").read_text(encoding="utf-8")
        source=source.replace("size_t eco_state_size(void)",helper+"\nsize_t eco_state_size(void)")
    manifest={"schema":"ecosound.native.instrument.v1","version":VERSION,"source_repository":"https://github.com/techrote/ECOsound",
              "semantics_revision":FOUNDATION,"genome_id":ir["genome_id"],"ir_sha256":digest(json_bytes(ir)),
              "generated_source_sha256":digest(source.encode()),"backend":ir["backend"],"sample_rate":sample_rate,
              "profile":"DESKTOP-F64","active_nodes":len(active),"ring_bytes":ring_bytes,
              "restrictions":["oversample=1 only","fixed sample rate per generated source",
                 "noise and hold unsupported","modulated triangle unsupported","float64 tolerance, not bit identity",
                 "finite render uses start/end fades; indefinite streaming has no end fade",
                 "no parameter mutation except note initialization and note-off; no polyphony"],
              "compiler_sha256":digest(Path(__file__).read_bytes()),"template_sha256":digest(TEMPLATE.read_bytes())}
    if stochastic_seed is not None:
        manifest["version"]="ecosound-native-0.2-pcg64"
        manifest["profile"]="DESKTOP-F64-PCG64-COMPILE-SEED"
        manifest["stochastic"]=ir["stochastic"]
        manifest["restrictions"].remove("noise and hold unsupported")
        manifest["restrictions"].append("stochastic render seed fixed at compile time; identical seed on each note")
        if rng_nodes:
            manifest["pcg64_source_sha256"]=digest(Path(__file__).with_name("pcg64.c").read_bytes())
    return g,ir,source,manifest

def export(genome_path, output, sample_rate=44100, *, stochastic_seed=None):
    original=Path(genome_path).read_bytes()
    g,ir,source,manifest=compile_genome(json.loads(original),sample_rate,stochastic_seed=stochastic_seed)
    output=Path(output);output.mkdir(parents=True,exist_ok=True)
    manifest["input_sha256"]=digest(original)
    for name,data in {"genome.json":original,"ir.json":json_bytes(ir),"instrument.c":source.encode(),
                      "manifest.json":json_bytes(manifest)}.items():
        (output/name).write_bytes(data)
    return manifest

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("genome",type=Path,nargs="?")
    parser.add_argument("--out",type=Path)
    parser.add_argument("--sample-rate",type=int,default=44100)
    parser.add_argument("--support",action="store_true")
    parser.add_argument("--stochastic-seed",type=int,help="opt in to fixed compile-time NumPy PCG64 seed")
    a=parser.parse_args()
    if a.support:
        print(json.dumps({op:DEFERRED.get(op,"unmodulated only" if op=="triangle" else "implemented; qualification separate") for op in NODE_SPECS},indent=2))
        return
    if a.genome is None or a.out is None:parser.error("genome and --out required")
    try:print(json.dumps(export(a.genome,a.out,a.sample_rate,stochastic_seed=a.stochastic_seed),indent=2))
    except (ValueError,OSError) as exc:parser.exit(2,f"compile rejected: {exc}\n")

if __name__=="__main__":
    main()
