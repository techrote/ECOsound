"""Deterministic acoustic measurements and bounded behavioural descriptors.

The descriptors are search coordinates, not judgements of musical merit. See
``docs/ANALYSIS.md`` for definitions, calibration and important limitations.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from scipy.signal import find_peaks

ANALYSIS_VERSION = "ecosound.analysis.v2"
MAX_ANALYSIS_SAMPLES = 8_000_000
DESCRIPTOR_NAMES = ("brightness", "noise", "evolution", "impulsiveness", "harmonicity")
METRIC_NAMES = (
    "peak", "rms", "ac_rms", "dc", "dc_ratio", "crest_factor",
    "clipping_ratio", "silence_ratio", "zero_crossing_rate",
    "spectral_centroid_hz", "spectral_spread_hz", "spectral_rolloff_hz",
    "spectral_flatness", "spectral_flux", "spectral_entropy",
    "temporal_centroid", "attack_time_s", "decay_time_s", "periodicity",
    "harmonicity", "dominant_frequency_hz", "modulation_depth", "duration_s",
    "active_frame_ratio", "transient_density_hz", "spectral_centroid_std_hz",
)


def _unit(value: float) -> float:
    return float(np.clip(value, 0.0, 1.0))


def _input(samples: np.ndarray, sample_rate: int) -> np.ndarray:
    if isinstance(sample_rate, bool) or not isinstance(sample_rate, (int, np.integer)):
        raise ValueError("sample_rate must be an integer number of samples per second")
    if not 1000 <= sample_rate <= 384000:
        raise ValueError("sample_rate must be in [1000, 384000]")
    x = np.asarray(samples)
    if x.ndim != 1 or not x.size:
        raise ValueError("analysis requires a nonempty mono sample array")
    if x.size > min(sample_rate * 600, MAX_ANALYSIS_SAMPLES):
        raise ValueError("analysis exceeds the 600-second / 8-million-sample budget")
    if np.iscomplexobj(x):
        raise ValueError("analysis requires real-valued samples")
    return np.asarray(x, dtype=np.float64)


def _spectral_frames(x: np.ndarray, sample_rate: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, int, int]:
    n_fft = min(4096, max(256, 2 ** int(math.ceil(math.log2(sample_rate * 0.0464)))))
    hop = n_fft // 4
    # Center the first window at sample zero. A left-aligned Hann would erase
    # an excitation at sample zero because its first coefficient is exactly
    # zero, falsely making an impulse appear dark and tonal. Every frame centre
    # is an original sample position; no extra frame centres follow the render.
    padded = np.pad(x, (n_fft // 2, n_fft // 2))
    frame_count = 1 + (x.size - 1) // hop
    frames = np.lib.stride_tricks.sliding_window_view(padded, n_fft)[::hop][:frame_count]
    window = np.hanning(n_fft)
    windowed = frames * window
    # Weight the spectrum by the energy that actually reaches its FFT. Using
    # unwindowed energy would give an impulse at a Hann zero full voting weight
    # even though only the tiny DC-removal residual reaches that frame's FFT.
    frame_rms = np.sqrt(np.sum(windowed * windowed, axis=1) / np.sum(window * window))
    magnitude = np.abs(np.fft.rfft(windowed, axis=1))
    magnitude[:, 0] = 0.0  # DC is measured separately, never rewarded as timbre.
    frequencies = np.fft.rfftfreq(n_fft, 1.0 / sample_rate)
    return magnitude, frequencies, frame_rms, n_fft, hop


def _periodicity(x: np.ndarray, sample_rate: int) -> float:
    """Largest normalized autocorrelation *peak* for periods 40..2000 Hz.

    Uses at most a quarter second around the highest-energy block. This is a
    periodicity proxy, not harmonic-to-noise ratio or a fundamental estimator.
    """
    block = max(32, sample_rate // 50)
    starts = np.arange(0, max(1, len(x) - block + 1), block)
    if len(starts):
        energies = np.array([np.dot(x[s:s + block], x[s:s + block]) for s in starts])
        start = max(0, int(starts[int(np.argmax(energies))]) - block)
    else:
        start = 0
    y = x[start:start + max(64, sample_rate // 4)]
    y = y - np.mean(y)
    if len(y) < 16 or float(np.dot(y, y)) < 1e-16:
        return 0.0
    n = len(y)
    fft_size = 1 << (2 * n - 1).bit_length()
    spectrum = np.fft.rfft(y, fft_size)
    corr = np.fft.irfft(spectrum * spectrum.conj(), fft_size)[:n]
    energy = np.concatenate(([0.0], np.cumsum(y * y)))
    lo = max(2, int(sample_rate / 2000))
    hi = min(n // 2, int(sample_rate / 40))
    if hi <= lo + 2:
        return 0.0
    lags = np.arange(hi + 1)
    denominator = np.sqrt(np.maximum(energy[n - lags] * (energy[n] - energy[lags]), 1e-30))
    normalized = corr[:hi + 1] / denominator
    peaks, _ = find_peaks(normalized)
    peaks = peaks[(peaks >= lo) & (peaks <= hi)]
    return _unit(float(np.max(normalized[peaks]))) if len(peaks) else 0.0


def analyze(samples: np.ndarray, sample_rate: int) -> dict[str, Any]:
    """Measure normalized mono floating-point samples without changing them.

    Invalid shape/configuration raises ``ValueError``. Nonfinite or huge audio
    returns a JSON-safe rejection report, allowing a campaign to continue.
    """
    x = _input(samples, sample_rate)
    duration = len(x) / sample_rate
    finite = bool(np.all(np.isfinite(x)))
    metrics = {key: 0.0 for key in METRIC_NAMES}
    metrics["duration_s"] = float(duration)
    empty = {
        "schema_version": ANALYSIS_VERSION,
        "metrics": metrics,
        "descriptors": {key: 0.0 for key in DESCRIPTOR_NAMES},
        "finite": finite,
        "viable": False,
        "reasons": [],
    }
    if not finite:
        empty["reasons"] = ["nonfinite_samples"]
        return empty
    peak = float(np.max(np.abs(x)))
    metrics["peak"] = peak
    if peak > 1e6:
        empty["reasons"] = ["amplitude_budget_exceeded"]
        return empty
    dc = float(np.mean(x))
    rms = float(np.sqrt(np.mean(x * x)))
    ac = x - dc
    ac_rms = float(np.sqrt(np.mean(ac * ac)))
    metrics.update({
        "rms": rms, "ac_rms": ac_rms, "dc": dc,
        "dc_ratio": float(abs(dc) / max(rms, 1e-30)),
        "crest_factor": float(peak / max(rms, 1e-30)),
        "clipping_ratio": float(np.mean(np.abs(x) >= 0.999)),
        "silence_ratio": float(np.mean(np.abs(x) < 1e-4)),
        "zero_crossing_rate": float(np.mean(np.signbit(ac[1:]) != np.signbit(ac[:-1]))) if len(x) > 1 else 0.0,
    })
    reasons = []
    if rms < 1e-5:
        reasons.append("silent")
    if ac_rms < 1e-5:
        reasons.append("no_ac_energy")
    if abs(dc) > 0.1 and abs(dc) > 0.25 * rms:
        reasons.append("excessive_dc")
    if peak > 1.000001:
        reasons.append("out_of_range")
    if metrics["clipping_ratio"] > 0.02:
        reasons.append("excessive_clipping")
    if ac_rms < 1e-12:
        empty["reasons"] = reasons
        return empty

    # Scale only within the measurement calculation, preserving level-invariant
    # spectral shape and avoiding an absolute numerical floor at quiet levels.
    normalized = ac / max(float(np.max(np.abs(ac))), 1e-30)
    magnitude, frequencies, frame_rms, n_fft, hop = _spectral_frames(normalized, sample_rate)
    active = frame_rms > max(1e-5, float(np.max(frame_rms)) * 1e-3)
    weights = frame_rms[active] ** 2
    weights /= max(float(np.sum(weights)), 1e-30)
    mag = magnitude[active]
    if not len(mag):
        empty["reasons"] = reasons + ["no_active_frames"]
        return empty
    p = mag / np.maximum(np.sum(mag, axis=1, keepdims=True), 1e-30)
    centroids = np.sum(p * frequencies, axis=1)
    spreads = np.sqrt(np.sum(p * (frequencies - centroids[:, None]) ** 2, axis=1))
    power = mag * mag
    power_sum = np.maximum(np.sum(power, axis=1, keepdims=True), 1e-30)
    q = power / power_sum
    # Exclude the deliberately zero DC bin from flatness and entropy.
    spectral_power = power[:, 1:]
    floor = np.maximum(np.max(spectral_power, axis=1, keepdims=True) * 1e-12, 1e-30)
    guarded_power = np.maximum(spectral_power, floor)
    flatness = np.exp(np.mean(np.log(guarded_power), axis=1)) / np.mean(guarded_power, axis=1)
    cumulative = np.cumsum(q, axis=1)
    rolloff = frequencies[np.argmax(cumulative >= 0.85, axis=1)]
    entropy = -np.sum(q * np.log(np.maximum(q, 1e-30)), axis=1) / math.log(max(2, q.shape[1] - 1))
    all_p = magnitude / np.maximum(np.sum(magnitude, axis=1, keepdims=True), 1e-30)
    adjacent = active[:-1] & active[1:]
    fluxes = 0.5 * np.sum(np.abs(np.diff(all_p, axis=0)), axis=1)
    flux = float(np.mean(fluxes[adjacent])) if np.any(adjacent) else 0.0
    centroid = float(np.dot(weights, centroids))
    centroid_std = float(np.sqrt(np.dot(weights, (centroids - centroid) ** 2)))
    periodicity = _periodicity(normalized, sample_rate)
    energy = normalized * normalized
    energy_sum = float(np.sum(energy))
    temporal_centroid = float(np.dot(np.arange(len(x), dtype=float) / max(1, len(x) - 1), energy) / max(energy_sum, 1e-30))

    # 5-ms RMS envelope, computed without huge strided analysis allocations.
    envelope_block = max(1, round(sample_rate * 0.005))
    padded = np.pad(normalized, (0, (-len(normalized)) % envelope_block))
    envelope = np.sqrt(np.mean(padded.reshape(-1, envelope_block) ** 2, axis=1))
    envelope_peak = float(np.max(envelope))
    env = envelope / max(envelope_peak, 1e-30)
    peak_index = int(np.argmax(env))
    attack10 = np.flatnonzero(env[:peak_index + 1] >= 0.1)
    attack90 = np.flatnonzero(env[:peak_index + 1] >= 0.9)
    attack_time = float((attack90[0] - attack10[0]) * envelope_block / sample_rate) if len(attack10) and len(attack90) else 0.0
    decay = np.flatnonzero(env[peak_index:] <= 0.1)
    decay_time = float((decay[0] if len(decay) else len(env) - peak_index) * envelope_block / sample_rate)
    modulation_depth = float(np.std(env) / max(float(np.mean(env)), 1e-30))
    transient_peaks, _ = find_peaks(env, prominence=0.18, distance=max(1, round(0.025 * sample_rate / envelope_block)))
    avg_spectrum = np.sum(power * weights[:, None], axis=0)
    dominant_frequency = float(frequencies[int(np.argmax(avg_spectrum))])
    metrics.update({
        "spectral_centroid_hz": centroid,
        "spectral_spread_hz": float(np.dot(weights, spreads)),
        "spectral_rolloff_hz": float(np.dot(weights, rolloff)),
        "spectral_flatness": _unit(float(np.dot(weights, flatness))),
        "spectral_flux": _unit(flux),
        "spectral_entropy": _unit(float(np.dot(weights, entropy))),
        "temporal_centroid": _unit(temporal_centroid),
        "attack_time_s": attack_time,
        "decay_time_s": min(float(duration), decay_time),
        "periodicity": periodicity,
        "harmonicity": periodicity,
        "dominant_frequency_hz": dominant_frequency,
        "modulation_depth": modulation_depth,
        "active_frame_ratio": float(np.mean(active)),
        "transient_density_hz": float(len(transient_peaks) / duration),
        "spectral_centroid_std_hz": centroid_std,
    })

    # Coordinates are deliberately explicit and versioned. Brightness is a
    # log-frequency coordinate (50 Hz to Nyquist); "evolution" combines spectral
    # movement and envelope variability, not complexity or artistic progress.
    brightness = _unit(math.log2(max(50.0, centroid) / 50.0) / math.log2(sample_rate / 100.0))
    noise = _unit(math.sqrt(metrics["spectral_flatness"]))
    spectral_motion = _unit(flux * 4.0)
    envelope_motion = _unit(modulation_depth / 1.5)
    centroid_motion = _unit(centroid_std / max(centroid, 50.0))
    evolution = _unit(0.5 * spectral_motion + 0.3 * envelope_motion + 0.2 * centroid_motion)
    # Energy concentration measures sustained versus transient, without rewarding
    # trailing silence alone as spectral novelty.
    effective_fraction = float(np.sum(env * env) ** 2 / max(len(env) * np.sum(env ** 4), 1e-30))
    impulsiveness = _unit(1.0 - effective_fraction)
    return {
        "schema_version": ANALYSIS_VERSION,
        "metrics": metrics,
        "descriptors": {
            "brightness": brightness, "noise": noise, "evolution": evolution,
            "impulsiveness": impulsiveness, "harmonicity": periodicity,
        },
        "finite": True,
        "viable": not reasons,
        "reasons": reasons,
        "method": {"n_fft": n_fft, "hop_length": hop, "window": "hann_symmetric", "center": True, "padding": "zeros", "rolloff_fraction": 0.85},
    }


analyze_audio = analyze


def compact_visuals(samples: np.ndarray, sample_rate: int, points: int = 256) -> dict[str, Any]:
    """Small JSON-safe min/max waveform, RMS envelope and log-bin spectrum.

    These summaries are for browsing; measurements always use the full signal.
    """
    x = _input(samples, sample_rate)
    if not 16 <= points <= 2048:
        raise ValueError("visualization points must be in [16, 2048]")
    if not np.all(np.isfinite(x)) or float(np.max(np.abs(x))) > 1e6:
        raise ValueError("cannot visualize nonfinite or unbounded samples")
    count = min(points, len(x))
    boundaries = np.linspace(0, len(x), count + 1, dtype=int)
    waveform = []
    envelope = []
    for start, stop in zip(boundaries[:-1], boundaries[1:]):
        chunk = x[start:stop]
        waveform.append([round(float(np.min(chunk)), 6), round(float(np.max(chunk)), 6)])
        envelope.append([round((start + stop) / (2 * sample_rate), 5), round(float(np.sqrt(np.mean(chunk * chunk))), 6)])
    ac = x - np.mean(x)
    scale = max(float(np.max(np.abs(ac))), 1e-30)
    magnitude, frequencies, _, n_fft, hop = _spectral_frames(ac / scale, sample_rate)
    mean_power = np.mean(magnitude * magnitude, axis=0)
    edge = np.geomspace(max(20.0, frequencies[1]), sample_rate / 2.0, min(160, points) + 1)
    bands = []
    for lo, hi in zip(edge[:-1], edge[1:]):
        mask = (frequencies >= lo) & (frequencies < hi)
        if np.any(mask):
            bands.append([float(math.sqrt(lo * hi)), float(np.max(mean_power[mask]))])
    peak_power = max([value for _, value in bands] or [0.0])
    spectrum = [[round(hz, 2), round(float(max(-90.0, 10 * math.log10(max(power, 1e-30) / peak_power))) if peak_power > 0 else -90.0, 2)] for hz, power in bands]
    # Bounded spectrogram: time columns, log-frequency rows, dB below peak.
    time_indices = np.linspace(0, max(0, len(magnitude) - 1), min(96, len(magnitude)), dtype=int)
    freq_edges = np.geomspace(max(20.0, frequencies[1]), sample_rate / 2.0, 49)
    selected_power = magnitude[time_indices] ** 2
    spec_peak = float(np.max(selected_power))
    spectrogram = []
    spec_frequencies = []
    for lo, hi in zip(freq_edges[:-1], freq_edges[1:]):
        mask = (frequencies >= lo) & (frequencies < hi)
        if not np.any(mask):
            continue
        values = np.max(selected_power[:, mask], axis=1)
        db = np.maximum(-80.0, 10 * np.log10(np.maximum(values, 1e-30) / spec_peak)) if spec_peak > 0 else np.full_like(values, -80.0)
        spectrogram.append(np.round(db, 1).tolist())
        spec_frequencies.append(round(math.sqrt(lo * hi), 2))
    return {
        "waveform": waveform, "spectrum": spectrum, "envelope": envelope,
        "duration_s": round(len(x) / sample_rate, 6), "sample_rate": int(sample_rate),
        "spectrogram": {"db": spectrogram, "frequencies_hz": spec_frequencies, "times_s": np.round(time_indices * hop / sample_rate, 4).tolist()},
    }
