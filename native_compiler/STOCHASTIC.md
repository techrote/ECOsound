# Explicit PCG64 compile-seed profile

The default compile path still rejects active noise and hold. Opt in with
`python -m native_compiler.compiler genome.json --out export --stochastic-seed 0`.
The compiler uses the original NumPy SeedSequence tuple
(genome seed, render seed, source node index, seed offset) and embeds the
128-bit PCG64 initial state and increment in the generated C and IR.
The C code uses unsigned 64-bit arithmetic and a 32-bit-limb high multiply,
not compiler-specific 128-bit integers. It implements the XSL RR 128/64
recurrence and NumPy's 53-bit uniform conversion, with original color and
hold smoothing formulas. The render seed is fixed per export, and each
note reset restarts the same stream; independent per-voice seeds are not
yet implemented.

Local isolated primitive experiment (Linux GCC, NumPy 2.3.5, no fast math
or FP contraction): 24 seed tuples, 32,768 raw words each, 786,432 exact
raw-word comparisons; 552 noise/hold configurations across colors,
rates, smoothing, and 44.1/48 kHz, maximum primitive sample error
2.220446049250313e-16. This is not whole-graph or target qualification.
The new whole-graph tests compare seeded finite native renders against the
unchanged reference engine and verify partition identity.

The historical unseeded float64 profile, source template, reference
engine, and archived genomes remain unchanged. Modulated triangle still
requires a different streaming semantics contract. Oversampling, float32
DSP internals and fixed-point are not qualified by this profile.
