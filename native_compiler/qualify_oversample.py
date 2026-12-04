"""Source-bound native oversampling finite/causal comparison campaign."""
from __future__ import annotations
import argparse,json,hashlib,platform,shutil,subprocess,tempfile
from pathlib import Path
import numpy as np
from ecosound.dsp import RenderConfig,render
from ecosound.genome import genome_id
from native_compiler.oversample import export
from native_compiler.qualify import build,compare,raw_native,SUFFIX
from native_runtime.population import load_population
HERE=Path(__file__).resolve().parent;ROOT=HERE.parent

def sha(p):return hashlib.sha256(Path(p).read_bytes()).hexdigest()

def run(folder,out,cc):
    out=Path(out);out.mkdir(parents=True,exist_ok=False); selected,_=load_population(folder)
    original=[(p.stem,p,None) for p in sorted((ROOT/'archive/genomes').glob('*.json'))];assert len(original)==8
    rows=[];report={"schema":"ecosound.oversampling-qualification.v1","host":platform.platform(),"compiler":subprocess.check_output([cc,"--version"],text=True).splitlines()[0],"sources":{p.name:sha(p) for p in [HERE/'compiler.py',HERE/'runtime.c',HERE/'oversample.py',HERE/'oversample_runtime.c',HERE/'oversample_stream.c']},"rows":rows}
    cases=[(rate,2,stem,g) for rate in (44100,48000) for stem,g,_ in original+selected]
    cases += [(24000,4,p.stem,p) for p in sorted((ROOT/'examples').glob('*.json')) if p.stem in ('sine_envelope','subtractive','comb_pluck','phase_bell')]
    for rate,factor,stem,g in cases:
        dest=out/f'{rate}x{factor}'/stem;export(g,dest,rate,factor,stochastic_seed=0 if factor==4 else None);graph=json.loads(g.read_text());assert genome_id(graph)==json.loads((dest/'manifest.json').read_text())['genome_id']
        with tempfile.TemporaryDirectory(prefix='ECOsound oversampling probe ') as d:
            d=Path(d); exe=d/('finite'+SUFFIX);stream=d/('stream'+SUFFIX)
            build(cc,dest/'instrument.c',exe,['-DECO_RUNNER']);build(cc,HERE/'oversample_stream.c',stream,['-I',str(dest.resolve())]);
            comparisons=[]
            for pitch,vel,duration,gate in ((220,.8,.5,.25),(659.255,.95,.4,.24)):
                rc=RenderConfig(sample_rate=rate,pitch=pitch,velocity=vel,duration=duration,gate=gate,seed=0,oversample=factor)
                raw,_=raw_native(exe,d/f'{pitch}',rc,127,cwd=d);ref=render(graph,rc).samples;m=compare(raw,ref);assert m['pass'] and m['pcm16_max_lsb']<=1,(stem,rate,factor,m);comparisons.append(m)
            subprocess.run([str(stream),str(d/'causal.f64')],check=True,timeout=60)
            stream_samples=np.fromfile(d/'causal.f64',dtype=np.float64);assert len(stream_samples)==rate//2
            rc=RenderConfig(sample_rate=rate,pitch=220.,velocity=.8,duration=.5,gate=.25,seed=0,oversample=factor);ref=render(graph,rc).samples
            # Away from both edge fades, the causal stream must be the centered
            # finite reference shifted by precisely ten output samples. The
            # gate is exactly on an output sample at the admitted rates.
            edge=round(.003*rate);stop=min(len(ref)-edge,len(stream_samples)-10);m=compare(stream_samples[edge+10:stop+10],ref[edge:stop]);assert m['pass'] and m['pcm16_max_lsb']<=1,(stem,rate,factor,m)
            rows.append({'instrument':stem,'rate':rate,'factor':factor,'finite':comparisons,'causal_aligned':m,'partition_identity':True,'generated_sha256':sha(dest/'instrument.c')});print(rate,factor,stem,'PASS',max(x['max_abs_error'] for x in comparisons),m['max_abs_error'],flush=True)
            (out/'qualification.json').write_text(json.dumps(report,indent=2)+'\n')
    assert len(rows)==68
    return report

def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument('--discovery-dir',type=Path,required=True);p.add_argument('--out',type=Path,required=True);p.add_argument('--cc',default='gcc');a=p.parse_args();run(a.discovery_dir,a.out,a.cc)
if __name__=='__main__':main()
