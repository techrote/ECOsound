"""Versioned native 2x/4x decimation profile, preserving default compiler ABI.

Finite render: centered Kaiser FIR matching reference zero-padding and fades.
Streaming: causal FIR with 10 output-frame nominal group delay. No lookahead.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
from scipy import signal
from native_compiler.compiler import compile_genome, CompileError, json_bytes, digest

HERE=Path(__file__).resolve().parent
SYMBOLS="EcoState eco_state_size eco_state_alignment eco_sample_rate eco_abi_version eco_genome_id eco_init eco_note_off eco_set_render eco_panic eco_process".split()

def compile_oversampled(genome,rate=48000,factor=2,*,stochastic_seed=None):
    if isinstance(rate,bool) or not isinstance(rate,int) or not 8000<=rate<=96000:
        raise CompileError("invalid output sample rate")
    if isinstance(factor,bool) or factor not in (2,4) or rate*factor>96000:
        raise CompileError("2x/4x profile requires internal rate <= 96000 Hz")
    g,ir,source,manifest=compile_genome(genome,rate*factor,stochastic_seed=stochastic_seed)
    body,sep,runner=source.partition("#ifdef ECO_RUNNER\n")
    if not sep:raise CompileError("native runner template changed")
    begin=body.index("    y=clip(y,-0.98,0.98);\n")
    end=body.index("    if(!isfinite(y))return -2;",begin)
    # Keep the raw high-rate DC blocker and soft knee; the reference applies
    # clipping and finite edge fades AFTER decimation, not before it.
    body=body[:begin]+body[end:]
    coefficients=signal.firwin(20*factor+1,1/factor,window=("kaiser",8.6))
    defines="\n".join(f"#define {x} raw_{x}" for x in SYMBOLS)+"\n"
    undefs="\n".join(f"#undef {x}" for x in SYMBOLS)+"\n#undef ECO_SR\n"
    template=(HERE/"oversample_runtime.c").read_text(encoding="utf-8")
    wrapper=template.replace("@RATE@",str(rate)).replace("@FACTOR@",str(factor)).replace("@ID@",ir["genome_id"]).replace("@TAPS@",", ".join(repr(float(x)) for x in coefficients))
    source=defines+body+undefs+wrapper+"\n"+sep+runner
    ir["oversampling"]={"schema":"ecosound.oversampled.v1","factor":factor,"output_rate":rate,"internal_rate":rate*factor,"taps":coefficients.tolist(),"finite":"centered zero-padded FIR, final clip and fades","streaming":"causal, 10 output-frame group delay, no future event lookahead"}
    manifest.update({"version":"ecosound-native-0.3-oversampled","profile":"DESKTOP-F64-OVERSAMPLED-V1","sample_rate":rate,"internal_sample_rate":rate*factor,"oversampling":ir["oversampling"],"ir_sha256":digest(json_bytes(ir)),"generated_source_sha256":digest(source.encode()),"oversample_generator_sha256":digest(Path(__file__).read_bytes()),"oversample_runtime_sha256":digest((HERE/"oversample_runtime.c").read_bytes())})
    manifest["restrictions"]=[r for r in manifest["restrictions"] if r not in ("oversample=1 only","finite render uses start/end fades; indefinite streaming has no end fade")]
    manifest["restrictions"] += ["internal rate <= 96000 Hz", "finite and streaming FIR phase intentionally differ", "streaming group delay 10 output frames; no end fade"]
    return g,ir,source,manifest

def export(genome_path,out,rate=48000,factor=2,*,stochastic_seed=None):
    original=Path(genome_path).read_bytes();g,ir,src,manifest=compile_oversampled(json.loads(original),rate,factor,stochastic_seed=stochastic_seed)
    out=Path(out);out.mkdir(parents=True,exist_ok=True);manifest["input_sha256"]=hashlib.sha256(original).hexdigest()
    for name,data in {"genome.json":original,"ir.json":json_bytes(ir),"instrument.c":src.encode(),"manifest.json":json_bytes(manifest)}.items(): (out/name).write_bytes(data)
    return manifest

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("genome",type=Path);p.add_argument("--out",type=Path,required=True);p.add_argument("--sample-rate",type=int,default=48000);p.add_argument("--factor",type=int,default=2);p.add_argument("--stochastic-seed",type=int);a=p.parse_args();print(json.dumps(export(a.genome,a.out,a.sample_rate,a.factor,stochastic_seed=a.stochastic_seed),indent=2))
if __name__=="__main__":main()
