# Owner evaluation guide

ECOSOUND contains a population of evolved synthesizer graphs and their rendered
audio. The first evaluation needs only the supplied WAV files. The laboratory
adds graph inspection, ancestry, rendering, mutation, breeding and new searches.
No synthesizer hardware, audio interface, MIDI controller or GPU is required.

## Start here

Open `archive/reels/five-minute.wav` in an audio player. Its accompanying JSON
indexes the eight excerpts by time, instrument ID and name. The reel is a brief
orientation; the **five-minute** label describes the guided listening session,
not the duration of that WAV file. Individual previews are in `archive/audio/`;
longer six-note phrases are in `archive/phrases/`. Every file is ordinary mono
16-bit PCM WAV at 44,100 Hz. Preview peaks are bounded, but playback volume is
under your control: start at a comfortable low level.

For the full laboratory, clone the GENESIS branch and install the qualified
dependencies in a virtual environment:

```sh
git clone --branch genesis/ecosound-001 https://github.com/techrote/ECOsound.git
cd ECOsound
python -m venv .venv
# Linux/macOS: source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1
python -m pip install -r requirements-qualified.txt
python -m pip install -e . --no-deps
python -m ecosound serve
```

The server opens `http://127.0.0.1:8765`. Keep its terminal running. Stop it with
Ctrl+C. New work is saved in `.ecosound-local/`; the supplied population remains
available for comparison. The launchers `Start-ECOSOUND.cmd` and
`start-ecosound.sh` provide a checked setup path for a git checkout or a verified
owner package. See [delivery details](DELIVERY.md) for package verification,
Python versions, first-run dependency access and platform qualification.

## Five-minute audition

Use the eight featured organisms at the start of the archive. Play the short
preview, then the six-note phrase. Compare a dark, concentrated spectrum with a
bright, noisy one, and a short onset with sustained or changing energy. The
phrase uses several pitches and two contrasting velocities; it is intentionally
the same test for every organism.

Select an instrument to inspect its waveform, spectrum, spectrogram, graph and
measurements. A dark or bright descriptor is a calibrated computational feature.
It is not a recommendation about musical quality. Mark favourites according to
your own listening; favourites are stored in the browser on that machine.

## Fifteen-minute archive tour

The first twenty organisms form the guided tour. `archive/reels/archive-tour.wav`
and its JSON index make a quick comparison possible without launching Python.
In the laboratory, explore the phenotype map and switch between cards spanning
its different regions. Follow up with the corresponding phrases. Spend the
remaining time on a few full records and graphs instead of trying to rank every
candidate in one sitting.

The complete set of phrase WAVs is the deep listening set. The order is selected
for measured phenotype and operator diversity, weighted by technical quality;
it is not a listening panel's ranking. All candidates are marked as not yet
human-listened in the delivered provenance.

## Lineage test

Choose an organism and open its lineage view. Each ancestor has an ID, generation,
parents, mutation or crossover event, measured descriptors and technical quality.
The full instrument JSON includes every reachable ancestor's genome, including
ancestors no longer present in an archive cell. The final organism is also present
in that ordered ancestry. For a crossover, follow both parents and distinguish
an actual subgraph transplant from an explicitly recorded mutation fallback.

The graph shows the expressed computation. Inactive genes can still belong to
the serialized genome, so genome identity alone does not prove acoustic novelty.
A changed topology can also be acoustically neutral under the test probes.

## Mutation and breeding test

Use **Mutate** on a favourite, then compare the children with the parent. New
children undergo the same short search probes and broader audition checks before
appearing. A rejected child is an ordinary search outcome. Inspect the recorded
event to see whether the mutation changed a parameter, a connection, an operation,
the output, or a subgraph.

Choose a second organism and use the breeding control to transfer a dependency
subgraph. Some crosses are useful; others are neutral or fail qualification.
Their ancestry records make this distinction inspectable. A child is not assigned
the donor's exact noise waveform because stochastic nodes derive their streams
from the receiving genome and node indices.

Headless equivalents accept either a genome JSON or a full instrument JSON:

```sh
python -m ecosound mutate path/to/instrument.json --output children --count 6 --seed 47
python -m ecosound breed path/to/first.json path/to/second.json --output hybrid.json --seed 47
python -m ecosound render children/child-01.json --output child-01.wav --phrase
```

## Evolution test

Launch a small campaign in the laboratory and watch occupied cells accumulate.
The live map describes the current campaign. New qualified descendants are added
to the local population when the run completes or is stopped. The stop control
requests a checkpoint at a candidate boundary; it does not discard the run.

The command line provides larger, resumable runs:

```sh
python -m ecosound campaign --output my-campaign --evaluations 256 --seed 47 --workers 2
python -m ecosound campaign --output my-campaign --evaluations 512 --resume
python -m ecosound curate --campaign my-campaign --output my-population --count 24
python -m ecosound serve --archive my-population --workspace my-local-work
```

The resumed budget is the **total**, including completed candidates. Exact resume
checks scientific source and numerical environment as well as lineage integrity.
If those have changed, start a new campaign or restore its recorded source and
dependencies. Completed mission records may be gzip-compressed; the CLI expands
them when an explicit resume is requested.

## Technical reproduction test

```sh
python -m ecosound verify --archive archive --rerender 48 --output verification.json
python -m unittest discover -s tests -v
python -m ecosound benchmark --repeats 16 --output benchmark.json
```

Verification checks archive file hashes, genome identities, complete ancestry and
representative float64 rerenders. Use `--tolerant` only when evaluating a different
numerical platform; the report still discloses exact equality and the measured
PCM error. It never silently changes the expected hash. A manual preview render
must use the exact configuration in the instrument's `provenance.preview.config`
to test its recorded identity. A different pitch, duration or gate intentionally
produces a different phenotype.

## What remains for human evaluation

The delivered evidence establishes bounded finite audio, reproducible computation,
measured behavioural diversity, ancestry and working software paths. Listen for
harshness, fatigue, useful pitch response, expressive range, intentional silence,
transients, aliasing and how an instrument behaves in a musical context. Some
graphs ignore note gate; some do not follow input pitch; velocity primarily scales
output amplitude. These are current semantics, not missing hardware tests.

The engine renders independent mono notes from rest. Live MIDI, polyphonic voice
allocation, continuous legato state, DAW plug-in integration and real-time driver
latency have not been implemented or qualified. Musical usefulness and subjective
sound quality remain for the owner's listening.
