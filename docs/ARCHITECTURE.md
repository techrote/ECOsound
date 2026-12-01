# Architecture decisions

## Product boundary

ECOSOUND is an offline instrument-discovery engine and a local browser laboratory.
NumPy arrays and SciPy's compiled filters provide fast numerical rendering without
a native build step. The public engine is independent of the browser, a DAW, MIDI,
an audio interface, another repository or a network service. A Python process can
run a complete campaign and export inspectable results with no GUI.

## Representation

A genome is a versioned JSON object containing an ordered, acyclic graph of mono
signals, an output node, a seed and output gain. References always point backwards.
Each operation has an explicit arity and bounded parameters. Signal values have
one normalized numerical domain; an oscillator may consume a signal as modulation.
The representation does not claim a sophisticated type system it does not enforce.
Feedback is encapsulated inside causal stable delay/comb operations; graph cycles
are rejected. This preserves an open topology search while making cost predictable.

## Scientific contracts

The genotype identifies computation. Its phenotype is measured only under a named
render configuration and excitation probe. A genome identity alone never implies
one acoustic result. Every retained result records the renderer version, dependency
versions, probe settings, seed and audio hash. Exact hashes establish repeatability
within a qualified numerical environment; cross-platform equality is tested or
reported with tolerances rather than assumed.

Technical viability is separate from aesthetic value. Search descriptors are
bounded computational features. Archive competition compares a transparent
technical score within behavioural niches. Names and family labels are descriptions
of measurements and graph structure, not evidence of human listening.

## Search and persistence

MAP-Elites retains a viable representative per descriptor cell. Mutations alter
parameters and topology; compatible subgraph transplantation explores recombination.
Novelty can influence parent selection using distances in descriptor space.
Campaigns assign random choices before ordered evaluation, preserve PRNG/checkpoint
state and append ancestry records. The checkpoint is the authoritative transaction
boundary for resumption. Search and audition renders are deliberately distinct:
short probes support throughput, while exported phrases test broader response.

## Scope decisions

No real-time audio driver, plugin SDK, universal compiler, distributed scheduler,
neural embedding model or external integration is required for the core mission.
The owner can play WAV files using their ordinary browser or player. A local HTTP
server adds mutation, breeding, rendering and bounded campaigns. The exported
population remains browsable with a static HTTP server.

## Research basis

- Mouret and Clune, *Illuminating search spaces by mapping elites* (2015):
  https://arxiv.org/abs/1504.04909
- García, *Automatic generation of sound synthesis techniques* (MIT, 2001):
  https://dspace.mit.edu/entities/publication/cf010a96-1e5d-48d7-9a43-4f0f6079de97
- García, *Towards the automatic generation of sound synthesis techniques*
  (AES, 2000): https://sound.media.mit.edu/Papers/ragoAES2000.pdf

The implementation uses these ideas as design references. It is not a reproduction
of their experimental protocols and makes no comparative performance claim.
