# ECOSOUND — Instrument Compiler 001 (candidate)
 
**Draft/HOLD.** Musical acceptance is not an automated test. This package is a first native compiler laboratory, not a plugin or embedded firmware release.

## Start here

Open a folder under instruments. Each qualified folder contains the original genome, readable generated C11, IR, manifest, native audition executable, native/reference single note and six-note phrase WAVs. Evolved folders also contain source ancestry. The audio uses the reference at **oversample=1**, unlike the original archive previews at oversample=2. No normalization is used. Listen to the matched WAV files; consult qualification.json for the aggregate results and each manifest for numerical differences.

The native audition executable requires no Python. Run from a command prompt or terminal (on Linux chmod +x audition after extraction):

    audition.exe "C:\Temp\my sound" 220 0.8 1.2 0.7 128

On Linux use ./audition instead. Arguments are output prefix, pitch Hz, velocity, duration seconds, gate seconds, block size. This creates .wav plus host-native-endian .f64 raw samples. --describe prints instrument identity, sample rate, ABI and exact state size. The executable is an offline audition, not a live soundcard application.

## Compile a genome

From this directory:

    python -m native_compiler.compiler --support
    python -m native_compiler.compiler instruments/eco-baa358b761c7/genome.json --out "my instrument" --sample-rate 44100
    gcc -std=c11 -O2 -ffp-contract=off -fno-fast-math -DECO_RUNNER "my instrument/instrument.c" -lm -o "my instrument/audition.exe"

The compiler needs Python 3.11+ and the supplied reference schema; the native runner needs only the platform C runtime. For reference rendering, install requirements-qualified.txt into a virtual environment. Rebuild for your platform rather than running an executable for another OS.

## Contracts

- The original graph and validated defaults remain authoritative. Only output-reachable nodes are lowered, exactly as the reference renderer does. No rewrites of the Python engine.
- Intermediate representation identifies ordered active operations, immutable parameters, external pitch/velocity/gate, explicit state and delay buffers. Operations are audio-rate; coefficients are initialized per note. No control-rate approximation.
- Generated C uses per-instrument caller-owned state and explicit static ring storage. The sample-rate choice is compiled in (8–96 kHz). Native double precision, round-to-nearest-even, no fast-math or floating-point contraction. Same-process, single-owner thread.
- The ABI functions are eco_state_size, eco_state_alignment, eco_sample_rate, eco_abi_version, eco_genome_id, eco_init, eco_note_off, eco_set_render, eco_process and eco_panic. See generated source for exact signatures. Caller supplies suitably aligned state and output. Reinitialize for note-on/reset. Process up to 1024 mono samples per call, any partition. No allocation in the processing path by design. Negative return indicates failure; numerical failure clears state and zeroes remaining output. Panic clears state. Finite render mode applies known end fade, indefinite streaming applies only start fade. Continuous control updates, sample-offset event queue and polyphony are not implemented. Caller may use multiple independent states, but voice management is not qualified.
- All 29 operations are classified by --support. Noise and hold are refused when active because NumPy SeedSequence/PCG64 semantics are not ported. Audio-rate modulated triangle is refused because historical harmonic count depends on whole-buffer maximum frequency. Inactive nodes are ignored, even unsupported ones, because the reference does so. Chaos recurrence is sensitive to floating-point contraction. No oversampling/decimation, fixed-point, or stochastic substitution.
- The ring allocation is bounded from validated sample rate, parameter ranges, pitch and reference node guard. The 16 MiB ring ceiling is a desktop profile, not a microcontroller admission criterion. The state size includes padding and all node slots, including inactive ones. Executable file size is not text-section size. No instruction or hardware timing estimates are treated as measured data.
- GCC/Clang C11 are the first build targets; Windows MinGW GCC is the initial Windows route. No MSVC, VST3, embedded or actual hardware claims. ESP32-S3 and classic ESP32 require a float32 backend with independent error and hardware measurements; long delay lines may exceed internal SRAM. FM-1 AC791N and RP2350/ESPluster are later adapter investigations. The source is ordinary portable C, not proof of those targets.
- The executable uses normal file I/O and allocation outside the DSP processing function. Clock measurements include process-call timer overhead and are CPU-time estimates on the recorded host; no hard real-time guarantee. The test harness checks irregular block partitioning, note-off, reset, panic, invalid bounds and silent velocity.

## Reproduce qualification in repository

    python -m native_compiler.qualify --cc gcc --out dist/native --source-sha <exact commit>

The qualifier uses the unchanged Python reference, complete float64 waveform comparison, PCM16 error, exact within-backend block partition comparisons, lifecycle harness, compiled native executions and actual extracted ZIP checks. Every reference comparison must have max absolute error at most 1e-6, not merely spectral similarity. Unsupported operations are explicitly reported; any evolved specimen failure prevents admission of an owner archive. The output archive has a file checksum ledger and an external extraction receipt.

Future work: independent review; stochastic exact port; modulated triangle/oversampling contract; float32 and embedded profiles; instrumentation and optimiser/interpreter comparison; polyphony and parameter/event interfaces; real-time audition and MHAC/VIBEWARE adapters. No changes to these repositories were made.
