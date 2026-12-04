# Independent runtime ABI witness — Draft/HOLD

Detached test donor; not an alternative Renaissance implementation.

The tested runtime.c and runtime.h are byte-for-byte identical to the files at bf8d1d3fe1c13751fac24261f04a55f713fcf3f8 and bc95932608a6b22387c246186592dd6e41cdf50a. Their Git blobs remained identical at cd56ee4d88ab7fff86a18dec8bca84d9eabc26e7.

- runtime.c: 4d568021cc36e9d0fe5eaf905d0fde3d80e514dd
- runtime.h: 4b83171942b7a4b5dbf1cb9c63e878732fc83793

Run from the repository root (POSIX shell):

```sh
set -eu
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cp native_runtime/runtime.c native_runtime/runtime.h "$tmp/"
cp qualification/independent-runtime-fixture/*.c "$tmp/"
cd "$tmp"
git hash-object runtime.c runtime.h
for rate in 44100 48000; do
  gcc -std=c11 -O2 -ffp-contract=off -fno-fast-math -Wall -Wextra -Werror -DFIXTURE_SR=$rate runtime.c independent_contract.c -lm -o check
  ./check
  clang -std=c11 -O1 -g -fno-omit-frame-pointer -fsanitize=address,undefined -ffp-contract=off -fno-fast-math -DFIXTURE_SR=$rate runtime.c independent_contract.c -lm -o check-san
  ./check-san
done
```

Local Linux qualification, 4 December 2026: all three compound groups passed in each of four configurations (GCC and Clang ASan/UBSan, 44.1 and 48 kHz). The controlled instrument is deliberately synthetic, including an injected processing fault at pitch 777 Hz. It is not an evolved instrument and its waveform/timing is not evidence of compiler numerical equivalence or real-device performance. No Windows execution, embedded timing, allocation interposition, or production admission is claimed.

The scheduled panic intentionally preserves future queued events. A host emergency stop should use the existing reset contract and separately manage the stream clock; do not treat a queued panic as an unconditional cancellation.

Additional owner-studio review at bc959326: device pumping, UI painting and recording-file output share the UI thread. Actual audio-underrun telemetry, device playback and MIDI integration need independent Windows qualification. The current headless DLL test does not exercise those paths. Fixed global gain scaling, voice-start costs, genuine DSP parameter automation, and musical usefulness also remain separate gates.

No change to the active Renaissance branch, compiler, reference engine, downstream projects or mainline. No new PR or CI admission is requested.
