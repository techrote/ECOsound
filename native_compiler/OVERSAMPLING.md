# Opt-in oversampling profile

The default compiler source and ABI are unchanged. Use
`python -m native_compiler.oversample GENOME.json --out export --sample-rate 48000 --factor 2`.
Internal rate must not exceed 96 kHz, so 4x is limited to output rates up to
24 kHz. Active stochastic nodes require the existing explicit compile seed.
Modulated triangle remains unsupported.

Finite processing uses the reference's centered Kaiser 8.6 FIR (20*factor+1
taps), zero padding, final clip and finite edge fades. Streaming uses the
same causal FIR with ten output-frame group delay; it never reads future
note events. The output sample clock and base gate remain aligned. Finite
and streaming boundary fades deliberately differ. No claim of universal
alias elimination or hard-real-time/embedded performance.

Reproduce with
`python -m native_compiler.qualify_oversample --discovery-dir dist/discovery --out dist/oversampling`.
The independent Linux rehearsal covered 32 instruments at both 44.1 and 48 kHz
(2x), and four representative 24 kHz 4x examples, including an explicitly seeded
noise-containing comb example. 136 finite + 68 delay-aligned causal waveform
comparisons passed, worst absolute error 8.06126e-14, zero PCM16 differences.
All 68 causal partition checks passed. Exact-head hosted replay remains required.
The oversampled exports are separate optional profiles, not the default DLL bank.

## Cross-platform discovery

The first Windows replay retained local MAP-Elites resume identity, equal
archive occupancies (81/64/61), and 24 selections, but only 20 selected genome
IDs matched the Linux roster. Run 47436602866 retained the rejected bank build
and its full adverse report. A separate canonical Linux replay is now the
source for both OS bank builds; Windows also executes a local replay and records
the exact divergence. Strict canonical roster checking remains mandatory.
