# Acoustic measurements and the laboratory interface

ECOSOUND measures rendered sounds to guide exploration. It does not infer that a
high score sounds good. The analysis and display contracts deliberately keep
raw measurements, normalized search coordinates and human judgements separate.

## Public contract

```python
from ecosound.analysis import analyze, compact_visuals

report = analyze(samples, sample_rate)
assert report["schema_version"] == "ecosound.analysis.v2"
metrics = report["metrics"]
coordinates = report["descriptors"]
visuals = compact_visuals(samples, sample_rate, points=160)
```

Input is a nonempty one-dimensional real-valued array of normalized mono
samples. Integer arrays are converted numerically, **not** implicitly decoded
from PCM. Decode PCM before analysis. Supported sample rates are integer values
from 1,000 to 384,000 Hz. Analysis is bounded to the smaller of 600 seconds and
8 million samples. Rendering has its own stricter budgets.

Malformed configuration raises `ValueError`. Nonfinite samples and extreme
amplitudes return a JSON-safe rejection report. A campaign can reject the
organism and continue without silently replacing NaNs with attractive metrics.
The input array is never modified.

The report contains `metrics`, `descriptors`, `finite`, `viable`, and explicit
`reasons`. The alias `analyze_audio` names the same implementation. No Librosa
dependency is required; the implementation uses NumPy and SciPy directly.

## Measurements and precise conventions

The spectrum is calculated after subtracting the whole-signal mean. DC is
measured separately and excluded from spectral rewards. The signal is scaled
inside spectral analysis only, so a quieter version of the same waveform has
the same spectral shape.

Frames use a symmetric Hann window, a power-of-two FFT at least 46.4 ms long
(bounded to 256–4,096 samples), and a quarter-window hop. The first frame is
centred on original sample zero. Half a window of zero padding is added at both
boundaries; frame centres remain original sample positions and never extend
past the render. Spectrogram timestamps identify these centres.

Frame RMS is computed from the **windowed** samples, normalized by Hann-window
energy. Inactive frames are excluded from spectral averages: normalized RMS
must exceed both `1e-5` and one thousandth of the loudest frame's RMS. Spectral
frame means are weighted by this windowed energy, so a transient at a Hann zero
cannot receive full weight while contributing almost no FFT energy. These
conventions are recorded in the report's `method` field.

| Measurement | Definition and interpretation |
| --- | --- |
| Peak | Maximum absolute original sample value. |
| RMS / AC RMS | Root-mean-square before / after removing global DC. |
| DC / DC ratio | Original sample mean; absolute mean divided by original RMS. |
| Crest factor | Peak divided by RMS; a linear ratio, not dB. |
| Clipping ratio | Fraction of original samples at or above 0.999 absolute amplitude. |
| Silence ratio | Fraction of original samples below `1e-4` absolute amplitude. |
| Zero-crossing rate | Adjacent sign changes of the DC-removed waveform divided by adjacent sample pairs. |
| Spectral centroid | Magnitude-weighted mean FFT-bin frequency, then energy-weighted over active frames. |
| Spectral spread | Square root of the magnitude-weighted frequency variance about each frame's centroid. |
| 85% roll-off | Lowest frequency bin containing at least 85% of frame **power**. |
| Spectral flatness | Geometric mean divided by arithmetic mean of non-DC power bins; the numerical floor is one trillionth of each frame's strongest bin. |
| Spectral entropy | Shannon entropy of normalized frame power, divided by log of the non-DC bin count. |
| Spectral flux | Mean total-variation distance (`0.5 * L1`) between adjacent L1-normalized magnitude spectra; only pairs of active frames count. |
| Temporal centroid | Sample-energy-weighted time coordinate, normalized to `[0,1]` over the complete render. |
| Attack time | Time from first 10% to first 90% crossing before the maximum of a 5-ms RMS envelope. |
| Decay time | Time after the envelope peak until the first 10% crossing; capped at render duration when no crossing exists. This is **not** reverberation T60. |
| Modulation depth | Standard deviation divided by mean of the normalized 5-ms RMS envelope. This can exceed one. |
| Transient density | RMS-envelope peaks with prominence at least 0.18, separated by at least 25 ms, per second. |
| Dominant frequency | Strongest bin in the averaged power spectrum. This is **not** a fundamental-frequency estimate. |
| Periodicity | Strongest local peak of overlap-normalized autocorrelation for periods corresponding to 40–2,000 Hz. At most a quarter-second window around the loudest block is used. |

The centroid convention follows the official Librosa magnitude-spectrum
definition. Power flatness uses the established geometric/arithmetic mean
ratio. Roll-off has several legitimate conventions; ECOSOUND explicitly uses
85% of power rather than assuming every library uses the same spectrum or
threshold. Sources: [Librosa centroid documentation][centroid],
[Librosa flatness documentation][flatness], [Librosa roll-off documentation][rolloff].

Peeters' descriptor survey and the aubio implementation provide useful
reference taxonomies for spectral, temporal and onset features. ECOSOUND's
normalized flux, periodicity proxy, envelope thresholds and coordinate
transformations are explicit engineering choices, not claims to replicate
every estimator in those systems. Sources: [Peeters' CUIDADO report][peeters]
and [aubio spectral description documentation][aubio].

## Five search coordinates

All coordinates are bounded to `[0,1]`. Their names are convenient labels for
specific formulas, not universal perceptual dimensions.

| Coordinate | Formula / intention |
| --- | --- |
| `brightness` | `log2(max(50, centroid_hz)/50) / log2(sample_rate/100)`, clipped. It spans 50 Hz to Nyquist on a logarithmic frequency scale. |
| `noise` | Square root of power spectral flatness. It expands the low-flatness region and is not a noise-source detector. |
| `evolution` | `0.5*clip(4*flux) + 0.3*clip(modulation_depth/1.5) + 0.2*clip(centroid_std/max(centroid,50))`. |
| `impulsiveness` | One minus the effective fraction of the 5-ms envelope carrying energy: `1 - sum(e²)²/(N*sum(e⁴))`. |
| `harmonicity` | The periodicity proxy described above. The UI labels it **Periodicity** to avoid overstating harmonic analysis. |

Stationary random noise has frame-to-frame spectral fluctuations and can score
as evolving. An inharmonic but recurring waveform can score as periodic. A long
release changes effective duration and impulsiveness. These are expected
limitations, not evidence of musical taste or cognition.

Brightness depends on the probe's sample rate because it is normalized to
Nyquist. Compare campaigns under identical probe definitions. The archive
preserves both the search-probe phenotype and the higher-rate audition
analysis; the interface's landscape uses the **search phenotype**.

## Viability and containment

Analysis rejects a candidate when any of these conditions holds:

- Samples are nonfinite or exceed the analysis amplitude budget (`1e6`).
- RMS or AC RMS is below `1e-5`.
- Absolute DC exceeds both 0.1 and one quarter of original RMS.
- Peak exceeds `1.000001`.
- More than 2% of samples have absolute amplitude at least 0.999.

This is one layer of technical qualification. A post-limiter waveform can
conceal an unstable or excessive internal signal. The evolution evaluator
records pre-guard peak/DC and guard-action diagnostics and penalizes internal
node guarding. Its current quality formula does **not** directly penalize
output-limiter occupancy or raw DC, and aggregated levels average the probes.
Inspect individual probe diagnostics when worst-case headroom matters. Do not
treat post-output boundedness as proof that every internal node was healthy.

The analysis does not currently measure perceptual loudness, clipping
audibility, pitch tracking accuracy, alias-free nonlinear synthesis, listening
fatigue, or artistic merit. No physical audio-interface or owner listening
qualification is implied.

## Browser laboratory

The interface is a dependency-free HTML/CSS/JavaScript client. The same client
supports a static archive and the local Python engine. Static exports need an
HTTP server; browser `file:` URLs are not the supported launch path.

The archive is loaded from `/archive/index.json`. Every waveform, spectrum,
spectrogram, coordinate and statistic comes from that data. Empty or missing
archives display an explicit empty state. No demonstration data is substituted. Source-campaign evaluation counts stay
separate from instruments created interactively in the local workspace.

The laboratory provides:

- Search, saved instruments in browser storage, sorting and a selectable
  two-dimensional phenotype map.
- One audio player, WAV download and a consistent multi-note audition phrase.
- Deterministic custom offline render controls for pitch, duration and velocity.
- Graph inspection, acoustic measurements, complete recorded ancestry with
  parent links and ancestor genomes, and JSON download/copy.
- Local mutation and compatible breeding with a parent/offspring comparison
  tray, explicit audition buttons, descriptor changes, and rejection details.
- Bounded campaign launch, live niche-map overlays, reconnect monitoring and
  a stop control that preserves the campaign checkpoint.
- Keyboard-accessible cards and map navigation, tab controls, labelled form
  inputs, responsive layouts and a reduced-motion mode.

The map's colour moves from mint toward coral as the noise coordinate grows.
Distance is descriptor distance, not an aesthetic ranking. Graph nodes with no
path to output are visually muted. All evolutionary actions are disabled in
read-only archive mode; ordinary browsing and audio playback remain available.
Playback requires an explicit user click. There is no live DSP audio path.

`compact_visuals()` emits min/max waveform buckets (which preserve brief peaks),
an RMS envelope, a log-binned mean spectrum, and a bounded spectrogram. These
are display summaries. Analysis always measures the original complete sample
array. A zero waveform is displayed at the spectral floor, never as a full-level
spectrum.

## Reference qualification

Run:

```sh
python -m unittest discover -s tests -p test_analysis.py -v
```

The reference corpus checks a known-frequency sine's RMS, peak, zero crossings,
centroid, periodicity and low flatness; frequency ordering of brightness; white
noise's broader/flatter spectrum and lower periodicity; level invariance;
exponential decay versus sustained energy; frequency-sweep motion; silence,
DC, clipping, nonfinite and enormous amplitudes; short inputs; malformed
configuration; repeat equality; input immutability; and honest bounded visual
summaries. Boundary-impulse regressions check that impulses at the beginning,
interior and final sample remain broad and spectrally flat; centred-spectrogram
timestamps must begin at zero and remain inside the render. The steady-sine
reference spans four seconds and keeps a strict 5-Hz centroid tolerance, so the
finite onset/offset transients do not dominate its steady-state assertion.
These 14 checks verify defined measurements, not listening quality.

## Analysis v2 correction and provenance

The initial v1 analyzer placed the first Hann window at sample zero. Its zero
coefficient could erase an onset impulse and classify it as dark and tonal. A
second issue gave unwindowed frame energy voting weight even when the Hann
window suppressed that frame's signal. Version 2 centres boundary windows and
weights only the energy reaching their FFT.

For a 0.5-amplitude impulse in 8,000 samples at 16 kHz, the corrected centroids
for positions 0, 1, 100, 4,000 and 7,999 span approximately 4,007.16–4,007.63 Hz;
power flatness exceeds 0.9998. The historical v1 onset result was approximately
15.79 Hz with flatness near zero. The expected ideal centroid is near one
quarter of the sample rate because a single impulse has equal-magnitude bins.
The small positive offset reflects the omitted DC bin and finite windowing.

This changes search coordinates, so old and new runs must not be merged as if
measured by the same analyzer. Campaign provenance binds scientific source
hashes, and a source mismatch blocks silent resume. Earlier evidence remains
historical; final qualification uses v2. The reproducible boundary-reference
record is `evidence/analysis-onset-regression-v2.json`.

[centroid]: https://librosa.org/doc/0.10.2/generated/librosa.feature.spectral_centroid.html
[flatness]: https://librosa.org/doc/0.10.2/generated/librosa.feature.spectral_flatness.html
[rolloff]: https://librosa.org/doc/0.10.2/generated/librosa.feature.spectral_rolloff.html
[peeters]: https://discussion.forum.ircam.fr/uploads/default/original/1X/ffa6a82f823873f864681994c271fb157e41a627.pdf
[aubio]: https://aubio.org/doc/latest/specdesc_8h.html
