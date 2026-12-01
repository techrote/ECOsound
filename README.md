# ECOSOUND

**Evolutionary synthesis, acoustic exploration and machine-discovered instruments.**

ECOSOUND is a local, offline-first laboratory for evolving bounded synthesizer graphs,
measuring their acoustic behaviour and retaining a diverse, reproducible population.

## Start the laboratory

Python 3.11 or newer is required. No audio interface, GPU or DAW is required.

```sh
python -m pip install -e .
python -m ecosound --help
python -m ecosound inspect archive
python -m unittest discover -s tests -v
```

The `archive/` directory contains actual campaign descendants, individual WAV
previews, six-note audition phrases, JSON genomes, ancestry and visual summaries.
Open the WAV files in your ordinary audio player. The population is expanded at
working milestones during GENESIS-001.

## Run evolution

```sh
python -m ecosound campaign --output my-campaign --evaluations 512 --seed 42
python -m ecosound campaign --output my-campaign --evaluations 1024 --seed 42 --resume
python -m ecosound curate --campaign my-campaign --output my-archive --count 24
python -m ecosound verify --archive my-archive --rerender 8
```

Resume uses the **total** candidate budget and validates configuration, engine
source and numerical environment. It reproduces an uninterrupted run, including
when the checkpoint falls inside an evaluation batch. Names and scores are
heuristic; retained records contain the actual graph, probes and ancestry.

For standalone synthesis, generate the explicitly hand-authored reference fixtures
with `python -m ecosound examples --output examples`, then render one:

```sh
python -m ecosound render examples/phase_bell.json --output bell.wav --phrase
```

Architecture and measurement definitions are documented in `docs/`. Mission
campaigns and numerical evidence live in `campaigns/` and `evidence/`.

Cloud execution can establish numerical safety, reproducibility and measured acoustic
diversity. Human listening remains the authority on musical usefulness.
