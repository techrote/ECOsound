"""Deterministic WAV interchange and a standard instrument audition phrase."""

from __future__ import annotations

import math
import wave
from dataclasses import asdict
from pathlib import Path
from typing import Any

import numpy as np

from .storage import array_hash, file_hash

PHRASE_VERSION = "ecosound.phrase.v1"
# Pitch is in Hz, note duration/gate/velocity are fixed, separated by 80 ms.
PHRASE_NOTES = (
    (110.0, 0.8, 0.48, 0.65),
    (220.0, 0.8, 0.48, 0.8),
    (329.6275569128699, 0.8, 0.48, 0.8),
    (440.0, 0.8, 0.48, 0.9),
    (220.0, 1.6, 1.1, 0.4),
    (220.0, 1.6, 1.1, 1.0),
)


def pcm16(samples: np.ndarray) -> np.ndarray:
    x = np.asarray(samples, dtype=np.float64)
    if x.ndim not in (1, 2) or (x.ndim == 2 and x.shape[1] not in (1, 2)):
        raise ValueError("WAV output must be mono or stereo")
    if not x.size or not np.all(np.isfinite(x)):
        raise ValueError("WAV output must be nonempty and finite")
    if float(np.max(np.abs(x))) > 1.000001:
        raise ValueError("WAV output exceeds normalized sample range")
    return np.rint(np.clip(x, -1.0, 1.0) * 32767.0).astype("<i2")


def write_wav(path: str | Path, samples: np.ndarray, sample_rate: int) -> dict[str, Any]:
    if isinstance(sample_rate, bool) or not isinstance(sample_rate, int) or not 8000 <= sample_rate <= 192000:
        raise ValueError("WAV sample rate must be an integer in [8000, 192000]")
    data = pcm16(samples)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1 if data.ndim == 1 else data.shape[1])
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        handle.writeframes(data.tobytes())
    return {
        "format": "PCM_S16LE", "sample_rate": sample_rate,
        "frames": len(data), "duration_s": len(data) / sample_rate,
        "sha256": file_hash(path), "float64_sha256": array_hash(samples),
        "dither": "none", "normalization": "none",
    }


def read_wav(path: str | Path) -> tuple[np.ndarray, int]:
    with wave.open(str(path), "rb") as handle:
        if handle.getsampwidth() != 2 or handle.getcomptype() != "NONE":
            raise ValueError("analysis currently accepts uncompressed 16-bit PCM WAV")
        if handle.getnchannels() not in (1, 2):
            raise ValueError("analysis currently accepts mono or stereo WAV")
        sample_rate = handle.getframerate()
        if handle.getnframes() > sample_rate * 600:
            raise ValueError("WAV exceeds the 600-second analysis budget")
        data = np.frombuffer(handle.readframes(handle.getnframes()), dtype="<i2").astype(np.float64) / 32767.0
        if handle.getnchannels() == 2:
            data = data.reshape(-1, 2).mean(axis=1)
    return data, sample_rate


def render_phrase(genome: dict[str, Any], sample_rate: int = 44100,
                  seed: int = 0, oversample: int = 2) -> tuple[np.ndarray, dict[str, Any]]:
    from .dsp import RenderConfig, render
    pieces, notes = [], []
    for pitch, duration, gate, velocity in PHRASE_NOTES:
        config = RenderConfig(sample_rate=sample_rate, duration=duration, pitch=pitch,
                              gate=gate, velocity=velocity, seed=seed, oversample=oversample)
        result = render(genome, config)
        notes.append({"config": asdict(config), "float64_sha256": array_hash(result.samples),
                      "diagnostics": result.diagnostics})
        pieces.extend((result.samples, np.zeros(round(sample_rate * 0.08), dtype=float)))
    samples = np.concatenate(pieces)
    return samples, {"schema": PHRASE_VERSION, "notes": notes, "gap_seconds": 0.08,
                     "duration_s": len(samples) / sample_rate,
                     "float64_sha256": array_hash(samples)}


def concatenate_reel(excerpts: list[np.ndarray], sample_rate: int,
                     gap_seconds: float = 0.6) -> tuple[np.ndarray, list[dict[str, float]]]:
    if not excerpts:
        raise ValueError("an audition reel needs at least one excerpt")
    if not math.isfinite(gap_seconds) or not 0.0 <= gap_seconds <= 10.0:
        raise ValueError("gap_seconds must be in [0, 10]")
    pieces, index, cursor = [], [], 0
    gap = np.zeros(round(gap_seconds * sample_rate))
    for excerpt in excerpts:
        index.append({"start_s": cursor / sample_rate, "duration_s": len(excerpt) / sample_rate})
        pieces.extend((excerpt, gap))
        cursor += len(excerpt) + len(gap)
    return np.concatenate(pieces), index
