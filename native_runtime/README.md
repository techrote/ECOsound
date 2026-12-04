# ECOsound performance runtime v1 — experimental / Draft-HOLD

This is an additive, detached C11 performance layer. It consumes the existing
generated instrument.c directly. The reference engine, historical generated DSP,
genomes, archive and compiler semantics are unchanged.

- Single audio/control owner: submit events in nondecreasing absolute frame
  order, then process interleaved float32 stereo blocks of 1–1024 frames.
- 1–32 voices, bounded 256-event ring, caller-owned output; allocation occurs
  only during create/destroy, with a 64 MiB cap on aggregate instrument state.
- Note identity, velocity, zero-velocity note-off, sustain, deterministic
  released-first/oldest voice stealing, 5 ms previous-sample steal fade,
  bounded configurable release tail, gain and pan smoothing, per-voice gain
  and pan, panic, reset, and fixed headroom based on configured voice count.
- Runtime gain/pan are performance-layer controls, not live mutation of
  compiled node parameters. Output is stereo panning of mono voices, not
  native stereo synthesis. No historical waveform-equivalence claim for the
  polyphonic mix/release/steal behavior.
- All API calls require external serialization. This is not a lock-free
  multi-producer queue or a measured hard-real-time guarantee. Note-on
  initializes bounded instrument state, potentially large; measure this cost
  separately from steady processing. Embedded hardware remains unmeasured.

Build a detached export using the existing compiler, then compile runtime.c
with the generated directory on the include path, C11, no fast math, no FP
contraction. For a shared library define ER_SHARED and use -shared (-fPIC on
Linux). The ABI is described in runtime.h. There is no dependency on Python
in the resulting native runtime, and no downstream repository is modified.
