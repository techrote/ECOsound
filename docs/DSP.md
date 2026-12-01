# Genome and rendering contract

ECOSOUND v1 renders a bounded, indexed synthesis graph with NumPy and SciPy. The
public graph is a directed acyclic graph (DAG); recurrent signal flow is contained
inside delay-based primitives with explicit stability limits. This choice permits
fast offline search and straightforward topology mutation without an audio device,
generated executable code, or a universal DSP compiler.

## Representation

```json
{
  "schema": "ecosound.genome.v1",
  "seed": 42,
  "nodes": [
    {"op": "sine", "inputs": [], "params": {"ratio": 1}},
    {"op": "env", "inputs": [], "params": {"attack": 0.01}},
    {"op": "mul", "inputs": [0, 1], "params": {}}
  ],
  "output": 2,
  "gain": 0.55
}
```

Node indices are zero based. Every input must refer to an earlier node. A genome
contains 1–32 nodes and selects one node as the mono output. Unused nodes remain
part of genotype identity but are omitted from execution. `normalize_genome`
expands defaults, while `canonical_json` uses sorted JSON keys and stable numeric
types. `genome_id` is SHA256 of that canonical JSON, including the genome seed and
inactive genes. A genotype identity is therefore not a claim of unique acoustics.

All ports have the **same signal domain**: a mono float64 sample array at the
internal sample rate. There is no separate audio/control type checker. A signal
may be reused as a modulator, an excitation, or an audio input wherever the node
arity permits it. The registry enforces port count and parameter bounds; the graph
format enforces causal ordering. This deliberately simple domain supports unusual
recombinations without pretending to have a richer type system.

Unknown operations, unknown parameters, unsupported schemas, Boolean-as-integer
indices, nonfinite numbers, malformed connectivity, out-of-range parameters,
forward references, cycles, and overlarge graphs are refused. Validation never
repairs a genome silently. Search owns the generation of legal alternatives.

## DSP vocabulary

The exact numeric bounds and defaults live in `ecosound/genome.py`'s `NODE_SPECS`
registry (module path: `ecosound.genome`). Each `NodeSpec` exposes minimum/maximum
arity, numeric `ParamSpec` records, category, and a relative cost estimate.

| Operation | Inputs | Meaning and consequential parameters |
| --- | ---: | --- |
| `sine` | 0–1 | Sine oscillator; pitch ratio, cents detune, phase; optional linear FM input. |
| `triangle` | 0–1 | Odd-harmonic triangle approximation, with at most 16 sinusoidal terms. |
| `saw` | 0–1 | Saw oscillator with a two-point polynomial BLEP step correction. |
| `pulse` | 0–1 | Variable-width pulse with a correction at both discontinuities. |
| `noise` | 0 | Seeded uniform noise, continuously blended toward low-pass or differentiated colour. |
| `impulse` | 0 | A single impulse or a bounded periodic impulse train; pulse width is explicit. |
| `lfo` | 0 | Sinusoidal modulation independent of the played note pitch. |
| `hold` | 0 | Seeded sample-and-hold with optional one-pole smoothing. |
| `chaos` | 0 | Sampled logistic map, 32 warm-up iterations, bounded map coefficient and update rate. |
| `env` | 0 | ADSR envelope, including correct release from the instantaneous gate-off level. |
| `decay` | 0 | Curved exponential envelope; `time` is the time to −60 dB. |
| `add` | 2 | Weighted sum with a convex balance parameter. |
| `mul` | 2 | Ring/amplitude modulation with depth and unipolar-bias controls. |
| `mix` | 2 | Weighted sum with optional polarity inversion of the second input. |
| `fm` | 1 | Sine carrier with through-zero linear FM, bounded instantaneous frequency. |
| `pm` | 1 | Sine carrier with phase modulation in radians. |
| `fold` | 1 | Periodic triangular wavefolding, gain and bias. |
| `drive` | 1 | Hyperbolic-tangent saturation, gain and bias. |
| `quantize` | 1 | Amplitude quantization with an integer level count and wet/dry mix. |
| `rectify` | 1 | Blend toward full-wave rectification. |
| `scale` | 1 | Signed scaling and bias. |
| `lowpass` | 1 | RBJ low-pass biquad, cutoff, Q, and pitch tracking. |
| `highpass` | 1 | RBJ high-pass biquad, cutoff, Q, and pitch tracking. |
| `bandpass` | 1 | RBJ constant-peak-gain band-pass biquad. |
| `slew` | 1 | One-pole low-pass smoothing. |
| `resonator` | 1 | Pitch-relative two-pole resonator, explicit decay time, wet/dry mix. |
| `delay` | 1–2 | Feedforward fractional delay with linear interpolation; optional time modulation. |
| `comb` | 1 | Causal feedback comb, fixed seconds or pitch-relative tuning, signed feedback and mix. |
| `allpass` | 1 | Delayed allpass with bounded signed feedback. |

The eight examples returned by `example_genomes()` are explicitly authored
baseline fixtures. They are not labelled as evolved discoveries. Their roles are
testing, an interpretable starting comparison, and optional search initialization.

## Rendering and excitation

```python
from ecosound.dsp import RenderConfig, render
from ecosound.genome import default_genome

result = render(default_genome(), RenderConfig(
    sample_rate=44100, duration=2.0, pitch=220.0,
    velocity=0.8, gate=1.2, seed=17, oversample=2,
))
result.save_wav("audition.wav")
print(result.audio_hash, result.provenance)
```

`pitch` is in hertz, `duration` and `gate` are seconds, `velocity` is in [0,1], and
phase parameters are cycles unless explicitly documented otherwise (`pm.index`
is radians). A missing gate means 70% of duration. The output length is
`round(duration * sample_rate)`; oversampling does not change that length.

Each render begins from initial rest. The default search-sized configuration is
22,050 Hz for 0.65 seconds. Valid public configurations span 8–96 kHz, 0.02–30
seconds, 16–8,000 Hz input pitch, and 1×/2×/4× internal sampling. A separate active
node-sample budget can refuse a large otherwise valid configuration. Phrase
rendering in `ecosound.audio` performs distinct note renders with their own
documented gates, velocities and gaps; it does not claim continuous voice state,
legato, polyphony, real-time playback, or live MIDI support.

Source frequencies and filter centres are bounded against the internal sample
rate. Oscillator ratio parameters remain inspectable even when a particular
high-note probe reaches that cap. Thus a single note's phenotype cannot establish
general pitch response: multiple probes are necessary.

## Containment and output policy

Validation occurs before audio allocation. The current render budget is 32 million
active node-samples and 96 million weighted node-samples. Cost weights are coarse
work estimates, not a claim of CPU-cycle equivalence. The maximum graph size and
primitive parameter bounds also cap oscillator sums, chaos iterations and delay
memory. The engine does not execute source code from a genome.

Every active node is checked for finite values and the expected vector shape.
Nonfinite output is a render failure, not substituted silence. Intermediate values
beyond ±32 are clipped as an emergency numerical guard; every intervention is
recorded by node and in the aggregate. Normal operators have much smaller natural
ranges, but resonances and serial gain can reach this guard.

The output stage applies genome gain and velocity, a causal 12 Hz DC blocker, and
a soft knee. Samples below magnitude 0.75 pass the knee unchanged. Above it, a
smooth saturating curve approaches magnitude 0.98. A 3 ms edge fade reduces file
boundary clicks. This also means a raw impulse at sample zero is suppressed unless
subsequent processing spreads or delays it; this is a stated excitation/output
interaction, not evidence that the impulse primitive is absent.

When oversampling is enabled, a polyphase FIR decimator follows the soft knee.
Any decimator overshoot is bounded to ±0.98 and counted. The export writer refuses
nonfinite and out-of-range input rather than quietly normalizing it. PCM16
quantization is deterministic, with no dither and no loudness normalization.

`diagnostics` preserves raw peak/RMS/DC, pre-limiter peak, the soft-knee fraction,
intermediate guard counts, post-decimation clipping, final peak/RMS/DC, and per-node
peaks. Selection must use these diagnostics in addition to analysing the bounded
waveform. A waveform that is finite after limiting has **not** thereby proved its
underlying synthesis graph intrinsically well behaved.

## Filter and feedback stability

Biquads use the RBJ formulas and execute as a second-order section. Cutoff is
bounded away from DC and Nyquist, and Q is positive and finite. The resonator sets
its pole radius to `exp(-ln(1000)/(decay*sample_rate))`, strictly inside the unit
circle, and places its poles at the played pitch times a ratio.

The comb recurrence is `y[n] = x[n] + g*y[n-D]`, with `D >= 1` and `|g| <= 0.97`.
Its wet signal is multiplied by `1-|g|`, bounding the absolute impulse-response
sum by one. This reduces the amplitude of high-feedback plucks; it avoids an
unearned fitness advantage from resonance gain. Negative feedback remains
available for different mode spacing. Tuning uses integer delay rounding, so its
fundamental is approximate rather than a fractional-delay string model.

The sparse recurrence is evaluated by reshaping samples into delay-length blocks
and running a first-order filter down the block axis. It takes O(N) work rather
than asking a dense high-order IIR routine to multiply thousands of zero
coefficients per sample. The allpass uses the same recurrence with `|g| <= 0.85`.
Graph-level arbitrary feedback and zero-delay loops are not implemented.

## Anti-alias policy and limitations

Saw and pulse steps use a two-point polynomial BLEP correction. Triangle sources
use a truncated odd-harmonic Fourier sum whose highest nominal harmonic is below
0.45 times the internal sample rate. These choices reduce source aliasing at low
search cost. They do not prove every modulated source alias-free.

FM/PM sidebands, folding, rectification, quantization, saturation, time modulation,
and limiting can create energy above Nyquist. Optional 2×/4× oversampling with FIR
decimation reduces some of this folded energy. **ECOSOUND v1 is not an alias-free
universal synthesizer.** A low-rate search phenotype may move when auditioned at
44.1 kHz with oversampling. Retained instruments therefore preserve exact search
probe provenance and distinct audition provenance.

One synthetic diagnostic uses a stationary 5 kHz saw at 48 kHz over one second.
The fraction of FFT energy outside the permitted harmonic bins was 0.005975 with
the correction and 0.131465 for a naïve sampled saw in the initial environment.
The regression test requires a tenfold reduction, not those exact values. This
single-frequency observation is not a perceptual or general aliasing guarantee.

## Reproduction guarantees

The renderer uses no process-global RNG. Noise and held randomness use an explicit
PCG64 generator seeded from genome seed, render seed, node index and seed offset.
The logistic map is deterministic and bounded. Exact repetition in the same
runtime has automated coverage, including exported WAV bytes.

`RenderResult.audio_hash` hashes canonical little-endian float64 samples.
`pcm16_hash` hashes just the quantized PCM payload. `save_wav` returns the hash of
the complete PCM WAV file. Render provenance stores schema, engine version,
genotype ID, full configuration, sample hashes, sample count, NumPy/SciPy/Python
versions, machine/platform, and safety diagnostics. Campaign and package layers
add source revision and lineage.

Exact floating-point equality across different CPUs, math libraries, NumPy/SciPy
versions, or operating systems is not promised. A failed exact hash across such a
boundary requires a documented numerical comparison; it must not be waved away as
automatically equivalent. `ecosound-dsp-1` identifies the semantics. An intentional
change in sample-producing behavior requires an engine-version change and new
evidence rather than rewriting old expected hashes.

## Qualification and primary research

`python -m unittest discover -s tests -p 'test_dsp.py' -v` checks known oscillator
frequencies and pitch tracking, velocity linearity, release during attack, filter
pass/reject behavior, analytical comb impulse trains, allpass impulse energy,
delay position, DC rejection, source alias reduction, all 29 operations at
minimum/default/maximum parameters, exact repetitions, oversampling length,
guard observability, pre-allocation budgets, and WAV bytes.

`python -m unittest discover -s tests -p 'test_genome.py' -v` checks identities,
default expansion, unsupported schemas, graph bounds, invalid connectivity,
nonfinite parameters, discrete parameter rules, inactive nodes, and registry
consistency. These tests establish numerical/structural properties, not musical
quality or pleasantness.

The following sources informed concrete choices:

- Julian F. Miller, [Cartesian genetic programming: its status and future](https://link.springer.com/article/10.1007/s10710-019-09360-6), 2020: indexed graph representation, shared subexpressions, inactive genes, and mutation-oriented search. ECOSOUND borrows these useful properties without claiming a faithful reproduction of every CGP algorithm.
- Robert Bristow-Johnson / W3C Audio Working Group, [Audio EQ Cookbook](https://www.w3.org/TR/audio-eq-cookbook/), 2021: low-pass, high-pass and constant-peak band-pass coefficient formulas.
- Julius O. Smith III, [Filtered-Feedback Comb Filters](https://www.dsprelated.com/freebooks/pasp/Filtered_Feedback_Comb_Filters.html): feedback-loop magnitude below unity as the stability condition. ECOSOUND's unfiltered feedback is the scalar special case.
- Julius O. Smith III, [DC Blocker](https://www.dsprelated.com/freebooks/filters/DC_Blocker.html): the causal one-pole/one-zero DC-blocking structure and gain normalization.
- Vesa Välimäki, Jussi Pekonen and Juhan Nam, [Perceptually informed synthesis of bandlimited classical waveforms using integrated polynomial interpolation](https://doi.org/10.1121/1.3651227), JASA 131(1), 2012: polynomial discontinuity correction. The implementation uses a simple two-point correction; it does not claim the paper's more advanced orders or perceptual results.
- SciPy, [`sosfilt`](https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.sosfilt.html) and [`lfilter`](https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.lfilter.html): second-order-section numerical behavior and axis-aware first-order recurrence execution.
