# Search, breeding and provenance

ECOSOUND searches for technically viable DSP graphs across acoustic behaviour space. It does not optimize a learned notion of musical taste. Every candidate is an inspectable genotype rendered under fixed probes; every parent, mutation and rejection remains in the campaign record.

## Research decisions

[Mouret and Clune's MAP-Elites paper](https://arxiv.org/abs/1504.04909) motivates keeping a best candidate in each region of explicitly chosen behaviour descriptors. We implement a rectangular archive whose axes and bin counts are configuration, not DSP assumptions. Empty cells accept any viable organism; occupied cells require strictly higher technical quality. Equal scores preserve the incumbent.

[Lehman and Stanley's novelty-search work](https://doi.org/10.1162/EVCO_a_00025) motivates exploring behavioural differences even when a scalar objective is misleading. Our `novelty` mode is a documented hybrid: MAP-Elites retention plus sparse-region parent selection. It is not presented as a reproduction of the original novelty-only algorithm. Novelty never compensates for silence or nonfinite output.

[Miller's account of Cartesian genetic programming](https://doi.org/10.1007/s10710-019-09360-6) supports an ordered computational graph as an evolvable representation. ECOSOUND uses variable-length DAGs with explicit numeric parameters and bounded stateful primitives, rather than the fixed-length integer chromosomes of canonical CGP. Backward-only references make valid construction and subgraph recombination straightforward. We avoid NEAT-style innovation bookkeeping in this first implementation.

## Public API

```python
from ecosound.evolution import CampaignConfig, run_campaign

config = CampaignConfig(
    name="evening-search", seed=42, evaluations=2048,
    mode="topology", target="any",
    axes=("brightness", "evolution"), bins=(12, 12),
    sample_rate=16000, duration=0.55,
    probe_pitches=(110.0, 440.0), probe_velocities=(0.8, 0.8),
    workers=2,
)
state = run_campaign(config, "campaigns/evening-search")
print(state.summary)
```

`state.archive` maps a cell key such as `"3,7"` to its full retained candidate record. `state.summary` reports evaluation count, coverage, quality-diversity score, generation depth, rejection counts, descriptor ranges, genotype operator counts and measured elapsed time. `run_campaign` also accepts `progress_callback(state)` after each batch and `should_stop()` before each batch. A requested stop preserves a resumable checkpoint.

Standalone functions are `random_genome(rng)`, `mutate(genome, rng, mode, strength)`, `crossover(parent_a, parent_b, rng)`, `evaluate_genome(genome, config)`, `archive_cell`, `novelty_score`, `inspect_lineage` and `load_checkpoint`. Random decisions use a supplied `random.Random`, never a global generator.

## Genotype construction and mutation

Founders are random compositions, not a small bank of authored presets. Generation varies the source, processor depth, connections, modulation sources, numeric parameters and final envelope. The generator probabilistically combines envelope or decay nodes with the graph; drones remain reachable. Sources include harmonic oscillators, noise, impulse streams and bounded chaos. Sources and intermediate nodes can remain inactive, as in graph-program representations with latent genetic material. The renderer executes only the output's dependency closure.

The default mutation sampler gives approximate pre-retry weights of 8/19 to parameters, 3/19 each to rewiring and adding a node, 2/19 to replacing an operation, and 1/19 each to deletion, duplication and output reassignment. Invalid or unchanged attempts are retried, so observed proportions differ. A bounded gain change guarantees a changed genotype if the retries produce no valid change.

Parameter changes operate in logarithmic space for logarithmic specifications and linear space otherwise. Bounds and integer constraints come from the shared DSP registry. Most selected offspring use a small perturbation strength of 0.08; the rest use 0.35. Some parameter changes resample across the allowed range. An unchanged **genotype** is retried; an unchanged **audio phenotype** is a legitimate observed neutral mutation and is recorded by comparison experiments.

| Mutation | Graph operation |
|---|---|
| Rewire | Replace an existing input with an earlier node, preserving causality. |
| Add | Append a processor driven by the current output and make it the new output. |
| Replace | Exchange an opcode and rebuild its parameters and required inputs. |
| Delete | Bypass a selected node through one of its inputs, then remove unreachable nodes. |
| Duplicate | Copy a node, perturb a parameter where available, and mix it with the output. |
| Output | Select another node as the output, exposing latent structure or simplifying expression. |

`parameter` mode freezes graph connectivity, opcodes and output within each lineage. It still receives the same configured random-founder injections as other evolutionary modes. Its population can therefore contain many founder topologies, even though its descendants cannot invent new topology. This distinction matters when reading comparisons.

## Subgraph breeding

Crossover chooses a recipient input and a donor node. It transfers the donor's complete dependency closure into that input and reconstructs both DAGs in postorder with fresh indices. This preserves causality and internal graph relationships; it does not splice raw indices between unrelated genomes.

The child must remain within 32 nodes. Oversized or identical outcomes are retried. If no useful transplant is available, a mutation fallback is returned and explicitly marked `crossover_fallback`; it is not counted as a successful transplant. All nominal parents remain recorded, while the event distinguishes actual donor use. Noise uses the recipient genome's seed, so a transplanted stochastic module retains its instructions and parameters but does not promise the donor's exact waveform.

The default crossover probability is 0.12 among evolved offspring, subject to at least two available elites. Parameter-only mode disables crossover. Event statistics report attempted, viable, archive-inserted and audio-identical offspring separately; graph validity alone is not evidence that recombination improves search.

## Probes, viability and technical quality

The default evaluation renders two 0.55-second notes at 16 kHz, 110 Hz and 440 Hz, both at velocity 0.8. The note gate is 62% of the probe duration. Each render starts independently with declared seed zero, which the renderer combines with genome/node seeds. The campaign record stores every probe's complete configuration, sample hash, PCM hash, renderer provenance, acoustic analysis and guard diagnostics.

Every probe must pass the analysis viability contract. A separate graph gate requires an audio-producing operation in the active dependency closure: sine, triangle, saw, pulse, noise, impulse, chaos, FM or PM. A disconnected oscillator cannot satisfy this gate. Early evolution discovered that an envelope alone could generate a DC-blocker onset transient and score highly; the gate explicitly rejects that path as `no_active_audio_source`. Pre-fix campaigns remain labelled negative evidence, with their original source snapshots.

Aggregate descriptor values are the arithmetic means over probes. Numeric metrics are also averaged, while rejection reasons retain the probe index. Descriptors are normalized to [0,1] using fixed definitions in the analysis module, not population-relative rescaling. Keeping this calibration fixed prevents the same waveform moving between archive cells because other candidates changed.

| Quality component | Weight | Meaning |
|---|---:|---|
| Audibility | 0.30 | A logarithmic AC-energy score, saturated by RMS 0.01. It does not keep rewarding louder outputs. |
| Headroom | 0.20 | Full score up to peak 0.75, decreasing toward peak 1. |
| Low DC | 0.15 | Penalizes the analysis DC-to-RMS ratio. |
| Spectral activity | 0.15 | A spectral-spread score saturated at 150 Hz. This mildly disfavors nearly pure tones. |
| Parsimony | 0.05 | Rewards smaller active graphs, with the 32-node limit as scale. |
| Guard cleanliness | 0.15 | Penalizes internal hard-guard intervention. Output soft limiting is recorded separately. |

All components lie in [0,1]. Invalid candidates receive zero quality and cannot enter the archive. `percussion`, `sustained` and `texture` targets mix 75% of this health score with a 25% target descriptor term. Percussion rewards impulsiveness; sustained rewards its complement; texture averages evolution and noise. These labels describe search pressure, not listening judgments or a guarantee of pitch response.

Two pitches reveal some response variation but do not constitute a full keyboard-range or velocity-response qualification. Average descriptors can hide large differences between notes. Inspect retained per-probe measurements before generalizing an instrument's behaviour.

## Archive and novelty

The default archive contains 12 × 12 cells over brightness and evolution. Alternative axes may use noise, impulsiveness and harmonicity, with one to four configured dimensions. The harmonicity descriptor is an autocorrelation periodicity proxy, not a harmonic-model fit. Values exactly equal to one map to the final cell.

Recorded candidate novelty is the mean Euclidean distance to its nearest `k=10` neighbours in the five-dimensional descriptor vector, divided by the square root of the dimension count. An empty history gives novelty one. The historical reference is a bounded FIFO of the latest 1,024 viable candidates by default. Duplicates stay in that history because repeated phenotypes are evidence of revisiting a region.

Ordinary MAP-Elites chooses an occupied cell uniformly. `novelty` mode weights parents by their distance from other archive elites, plus a 0.02 floor. This avoids permanently privileging a founder merely because its novelty was high when the archive was empty. New-cell acceptance and within-cell replacement still use technical quality. `random` mode is a useful baseline: all candidates are new random graphs, retained by the same archive rule, without selection-driven reproduction.

Phenotypic cells provide niches, but there is no claim of explicit genotype speciation. Two different graph families can collide in the same cell; conversely, one family can populate many cells. Operator multisets in summaries describe genotypes, including latent nodes, and must not be interpreted as a count of perceptually distinct families.

## Deterministic scheduling and resume

The coordinator creates complete batches of eight proposals by default, drawing all random choices in a fixed order. Workers evaluate proposals independently; results enter the archive in proposal order, never completion order. Worker count changes throughput without changing the search sequence in the qualified numerical environment. Batch size *does* change search dynamics because all proposals in a batch see the same preceding archive; it is part of the campaign identity.

When a total budget stops inside a batch, unused proposals and the RNG state after proposal generation are checkpointed. Extending 19 evaluations to 69 reproduces an uninterrupted 69-evaluation run, including complete lineage bytes. Replacing the total budget, worker count or checkpoint frequency is allowed during resume; changing search settings is refused.

Checkpoint provenance binds SHA256 hashes of genome, DSP, analysis and search source modules and records Python, NumPy, SciPy, platform and machine information. Exact resume refuses a different recorded source or environment. This is conservative: even a source-only formatting change requires using the original source snapshot or starting a new campaign. Exported genomes remain usable independently of campaign resume.

An initial checkpoint is written before work. Later checkpoints atomically replace a complete JSON file after flushing ancestry data. If execution stops abruptly, resume discards lineage lines newer than the last committed evaluation count; a truncated or unordered committed lineage is refused. Unexpected exceptions preserve the previous committed checkpoint rather than claiming a possibly partial transition. Candidate-level rendering or analysis exceptions become rejection records and do not terminate an ordinary campaign.

## Files and evidence

Each campaign writes:

- `config.json`: the declared total budget and search settings;
- `checkpoint.json`: full resumable state, including pending proposals, archive, PRNG state and source provenance;
- `lineage.jsonl`: every evaluated candidate, including rejected candidates, full genome, parents, event, probes and archive transition;
- `archive.json`: current cell elites in an easily consumed list;
- `summary.json`: campaign measurements, counters, descriptor ranges and provenance.

The semantic state signature excludes runtime timing and requested final budget. It includes archive records, RNG state, pending proposals, rejection counters and novelty history. Tests check exact resumed/uninterrupted state, worker-count invariance, ancestor closure, valid mutations and crossover, archive boundaries, injected candidate failures and damaged-checkpoint refusal.

`experiments/search_comparison.py` runs matched seeds for random, parameter, topology and novelty modes, preserving campaign data and the source snapshot. Its event census separates valid offspring from archive improvements and measures exact phenotype-neutral changes. These experiments establish behaviour of the implemented heuristics under a limited budget. They do not establish statistical superiority across synthesis problems or any musical-quality ranking.
