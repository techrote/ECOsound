# Native Windows studio: owner evaluation guide

Extract the complete runtime ZIP into a writable directory. Start
ECOsound-Studio.exe. It requires a compatible Windows 48 kHz stereo audio
endpoint; it uses native WinMM waveOut and the actual generated C libraries.
No Python interpreter or compiler is needed for playback.

Choose an evolved instrument, select polyphony, and play A W S E D F T G Y H U J K
or click the chromatic pads. The first available WinMM MIDI input is opened on
startup; reconnecting or changing devices requires restarting. MIDI note-on/off,
velocity and CC64 sustain are handled. Panic clears voices and queued audio.
Master gain, stereo pan and keyboard velocity are performance-layer controls.
Focus loss releases all voices. The waveform and simple 16-bin DFT are local
native output views. Record stores at most 60 seconds of submitted stereo PCM;
the WAV is saved beside the application. The export folder contains the
generated C, genome, IR, manifest and lineage. Both sample rates are supplied.

Headless --self-test loads and executes all 16 DLL exports without opening
hardware. It is not a GUI, MIDI, audio-device latency or audible quality test.
The GUI services a bounded preallocated waveOut ring from a timer; delayed GUI
messages can cause underruns and writing recordings can interrupt playback.
No hardware performance or hard-real-time claim is made. The studio is a first
native owner evaluator, not a completed full DAW: no graph mutation, live node
parameter automation, instrument layering, configurable MIDI device selector,
presets persistence or independent background evolution UI yet.

For a direct native C/C++ consumer, copy runtime.c and runtime.h together with
one generated instrument.c; see README.md. The supplied DLLs implement the
versioned er_* ABI, and the mono compiler ABI remains unchanged.

The expanded bank is produced by replaying `native_runtime.discover` and
running `native_runtime.qualify --discovery-dir dist/discovery --out dist/expanded-runtime`.
The original eight and the 24 selected descendants are retained. The expanded
headless `--self-test-expanded` requires and exercises all 64 DLLs, 32 at each
sample rate. Newly discovered names include a short genome suffix to disambiguate
duplicates. The expanded package contains the discovery report and independent
held-out waveform receipts at both sample rates. Actual MIDI/audio/GUI use still
requires physical Windows evaluation.
