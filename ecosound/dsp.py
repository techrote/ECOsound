"""Deterministic offline rendering of bounded synthesis DAGs.

There is no device dependency, global random state, graph code generation, or
unbounded recurrence. Each call starts every oscillator/filter/delay at rest.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import hashlib
import math
from pathlib import Path
import platform
import sys
from typing import Any, Mapping

import numpy as np
import scipy
from scipy import signal

from .audio import pcm16 as _export_pcm16, write_wav as _export_wav
from .genome import MAX_SEED, NODE_SPECS, active_node_indices, genome_id, normalize_genome

ENGINE_VERSION = "ecosound-dsp-1"
MAX_NODE_SAMPLES = 32_000_000
MAX_WEIGHTED_SAMPLES = 96_000_000
NODE_GUARD = 32.0
OUTPUT_LIMIT = 0.98


class RenderError(ValueError):
    """A render configuration or execution exceeded its bounded contract."""


@dataclass(frozen=True)
class RenderConfig:
    sample_rate: int = 22050
    duration: float = 0.65
    pitch: float = 220.0
    velocity: float = 0.8
    gate: float | None = None
    seed: int = 0
    oversample: int = 1

    def validate(self) -> None:
        if isinstance(self.sample_rate, bool) or not isinstance(self.sample_rate, int) or not 8000 <= self.sample_rate <= 96000:
            raise RenderError("sample_rate must be an integer in [8000, 96000]")
        for name, value, low, high in (("duration", self.duration, 0.02, 30),
                                       ("pitch", self.pitch, 16, 8000),
                                       ("velocity", self.velocity, 0, 1)):
            if isinstance(value, bool) or not isinstance(value, (float, int)) or not low <= value <= high or not math.isfinite(value):
                raise RenderError(f"{name} must be finite and in [{low}, {high}]")
        if self.gate is not None and (isinstance(self.gate, bool) or not isinstance(self.gate, (float, int))
                                     or not 0 <= self.gate <= self.duration or not math.isfinite(self.gate)):
            raise RenderError("gate must be None or finite seconds in [0, duration]")
        if isinstance(self.seed, bool) or not isinstance(self.seed, int) or not 0 <= self.seed <= MAX_SEED:
            raise RenderError(f"render seed must be an integer in [0, {MAX_SEED}]")
        if isinstance(self.oversample, bool) or not isinstance(self.oversample, int) or self.oversample not in (1, 2, 4):
            raise RenderError("oversample must be 1, 2, or 4")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class RenderResult:
    samples: np.ndarray
    sample_rate: int
    diagnostics: dict[str, Any]
    config: RenderConfig
    genome_id: str

    @property
    def audio_hash(self) -> str:
        """SHA256 of canonical little-endian float64 mono samples (not a WAV)."""
        return hashlib.sha256(np.asarray(self.samples, dtype="<f8").tobytes()).hexdigest()

    @property
    def pcm16_hash(self) -> str:
        return hashlib.sha256(pcm16(self.samples).tobytes()).hexdigest()

    @property
    def provenance(self) -> dict[str, Any]:
        return {"schema": "ecosound.render.v1", "engine_version": ENGINE_VERSION,
                "genome_id": self.genome_id, "config": self.config.to_dict(),
                "audio_sha256": self.audio_hash, "pcm16_sha256": self.pcm16_hash,
                "samples": int(len(self.samples)), "numpy_version": np.__version__,
                "scipy_version": scipy.__version__, "python_version": sys.version.split()[0],
                "machine": platform.machine(), "platform": platform.system(),
                "diagnostics": self.diagnostics}

    def save_wav(self, path: str | Path) -> str:
        return write_wav(path, self.samples, self.sample_rate)


def pcm16(samples: np.ndarray) -> np.ndarray:
    try:
        return _export_pcm16(samples)
    except ValueError as exc:
        raise RenderError(str(exc)) from exc


def write_wav(path: str | Path, samples: np.ndarray, sample_rate: int) -> str:
    """Write deterministic PCM16 WAV; return the complete file's SHA256."""
    try:
        return _export_wav(path, samples, sample_rate)["sha256"]
    except ValueError as exc:
        raise RenderError(str(exc)) from exc


def _rng(seed: int, render_seed: int, index: int, offset: int = 0) -> np.random.Generator:
    # SeedSequence is independent of Python's randomized hash() and global RNG.
    return np.random.Generator(np.random.PCG64(np.random.SeedSequence([seed, render_seed, index, offset])))


def _polyblep(phase: np.ndarray, step: np.ndarray | float) -> np.ndarray:
    """Two-point polynomial correction, applied at each step discontinuity."""
    dt = np.broadcast_to(np.maximum(step, 1e-12), phase.shape)
    correction = np.zeros_like(phase)
    left = phase < dt
    u = phase[left] / dt[left]
    correction[left] = 2 * u - u * u - 1
    right = phase > 1 - dt
    u = (phase[right] - 1) / dt[right]
    correction[right] = u * u + 2 * u + 1
    return correction


def _phase(base_hz: float, mod: np.ndarray | None, depth: float, n: int, sr: int,
           initial: float = 0.0, through_zero: bool = False) -> tuple[np.ndarray, np.ndarray | float]:
    if mod is None or depth == 0:
        f = np.clip(base_hz, 0, sr * 0.45)
        dt = f / sr
        return np.remainder(np.arange(n, dtype=np.float64) * dt + initial, 1), dt
    frequency = np.clip(base_hz * (1 + depth * mod), -sr * 0.45 if through_zero else 0, sr * 0.45)
    dt = frequency / sr
    # phase[n] is before that sample's advance; zero-modulation begins at phase.
    phase = np.empty(n, dtype=np.float64)
    phase[0] = initial
    if n > 1:
        phase[1:] = initial + np.cumsum(dt[:-1])
    return np.remainder(phase, 1), dt


def _oscillator(op: str, params: Mapping[str, float], inputs: list[np.ndarray],
                n: int, sr: int, pitch: float) -> np.ndarray:
    base = pitch * params["ratio"] * 2 ** (params.get("detune", 0) / 1200)
    phase, dt = _phase(base, inputs[0] if inputs else None, params.get("fm", 0), n, sr, params["phase"])
    if op == "sine":
        return np.sin(2 * np.pi * phase)
    if op == "saw":
        return 2 * phase - 1 - _polyblep(phase, dt)
    if op == "pulse":
        width = params["width"]
        return np.where(phase < width, 1.0, -1.0) + _polyblep(phase, dt) - _polyblep(np.remainder(phase - width, 1), dt)
    # A triangle's slope discontinuities are not step discontinuities. An
    # additive, finite odd-harmonic expansion avoids the erroneous BLEP fix.
    # Modulated triangles are still not guaranteed alias-free; oversample them.
    max_frequency = max(float(np.max(np.abs(dt))) * sr, 1)
    count = min(31, max(1, int(0.45 * sr / max_frequency)))
    y = np.zeros(n, dtype=np.float64)
    for harmonic in range(1, count + 1, 2):
        y += ((-1) ** ((harmonic - 1) // 2) / harmonic ** 2) * np.sin(2 * np.pi * harmonic * phase)
    return (8 / np.pi ** 2) * y


def _envelope(t: np.ndarray, gate: float, p: Mapping[str, float]) -> np.ndarray:
    def on(time: np.ndarray | float) -> np.ndarray:
        time = np.asarray(time)
        a, d, s, c = p["attack"], p["decay"], p["sustain"], p["curve"]
        return np.where(time < a, np.clip(time / a, 0, 1) ** c,
                        s + (1 - s) * np.clip(1 - (time - a) / d, 0, 1) ** c)
    return np.where(t < gate, on(t), float(on(gate)) * np.clip(1 - (t - gate) / p["release"], 0, 1) ** p["curve"])


def _biquad(x: np.ndarray, op: str, cutoff: float, q: float, sr: int) -> np.ndarray:
    w = 2 * np.pi * np.clip(cutoff, 5, 0.45 * sr) / sr
    c, s = math.cos(w), math.sin(w)
    alpha = s / (2 * q)
    if op == "lowpass":
        b = [(1 - c) / 2, 1 - c, (1 - c) / 2]
    elif op == "highpass":
        b = [(1 + c) / 2, -(1 + c), (1 + c) / 2]
    else:
        b = [alpha, 0, -alpha]
    a = [1 + alpha, -2 * c, 1 - alpha]
    sos = np.array([[*(np.array(b) / a[0]), 1, a[1] / a[0], a[2] / a[0]]])
    return signal.sosfilt(sos, x)


def _sparse_comb(x: np.ndarray, delay: int, feedback: float) -> np.ndarray:
    """Compute y[n]=x[n]+g*y[n-D] in O(N), not a dense D-order IIR."""
    delay = max(1, min(delay, len(x)))
    blocks = (len(x) + delay - 1) // delay
    padded = np.pad(x, (0, blocks * delay - len(x))).reshape(blocks, delay)
    return signal.lfilter([1], [1, -feedback], padded, axis=0).reshape(-1)[:len(x)]


def _node(op: str, p: Mapping[str, float], inputs: list[np.ndarray], config: RenderConfig,
          n: int, sr: int, t: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    if op in ("sine", "triangle", "saw", "pulse"):
        return _oscillator(op, p, inputs, n, sr, config.pitch)
    if op == "noise":
        x = rng.uniform(-1, 1, n)
        color = p["color"]
        if color < 0:
            warm = signal.lfilter([0.12], [1, -0.88], x) * 3
            return (1 + color) * x - color * warm
        bright = signal.lfilter([0.5, -0.5], [1], x)
        return (1 - color) * x + color * bright
    if op == "impulse":
        y = np.zeros(n)
        starts = np.array([0], dtype=int) if p["rate"] == 0 else np.rint(np.arange(0, config.duration, 1 / p["rate"]) * sr).astype(int)
        for offset in range(int(p["width"])):
            positions = starts + offset
            y[positions[positions < n]] = 1 / math.sqrt(p["width"])
        return y
    if op == "lfo":
        return np.sin(2 * np.pi * (p["rate"] * t + p["phase"]))
    if op == "hold":
        indices = np.floor(t * p["rate"]).astype(int)
        y = rng.uniform(-1, 1, int(indices[-1]) + 1)[indices]
        if p["smooth"] > 0:
            a = math.exp(-2 * np.pi * p["rate"] / (max(p["smooth"], 0.001) * 3 * sr))
            y = signal.lfilter([1 - a], [1, -a], y)
        return y
    if op == "chaos":
        indices = np.floor(t * p["rate"]).astype(int)
        count = int(indices[-1]) + 1
        values = np.empty(count)
        value = p["initial"]
        for i in range(count + 32):
            value = p["r"] * value * (1 - value)
            if i >= 32:
                values[i - 32] = 2 * value - 1
        return values[indices]
    if op == "env":
        return _envelope(t, config.duration * 0.7 if config.gate is None else config.gate, p)
    if op == "decay":
        return np.exp(-np.log(1000) * (t / p["time"]) ** p["curve"])
    if op in ("add", "mix"):
        right = inputs[1] * (-1 if p.get("invert", 0) else 1)
        return (1 - p["balance"]) * inputs[0] + p["balance"] * right
    if op == "mul":
        return inputs[0] * ((1 - p["depth"]) + p["depth"] * (p["bias"] + (1 - p["bias"]) * inputs[1]))
    if op == "fm":
        phase, _ = _phase(config.pitch * p["ratio"], inputs[0], p["index"], n, sr, p["phase"], True)
        return np.sin(2 * np.pi * phase)
    if op == "pm":
        phase, _ = _phase(config.pitch * p["ratio"], None, 0, n, sr, p["phase"])
        return np.sin(2 * np.pi * phase + p["index"] * inputs[0])
    if op == "fold":
        x = p["drive"] * inputs[0] + p["bias"]
        return 1 - np.abs(np.remainder(x + 1, 4) - 2)
    if op == "drive":
        return np.tanh(p["drive"] * inputs[0] + p["bias"])
    if op == "quantize":
        x = np.clip(inputs[0], -1, 1)
        steps = p["levels"] - 1
        q = 2 * np.rint((x + 1) * 0.5 * steps) / steps - 1
        return (1 - p["mix"]) * inputs[0] + p["mix"] * q
    if op == "rectify":
        return (1 - p["amount"]) * inputs[0] + p["amount"] * np.abs(inputs[0])
    if op == "scale":
        return inputs[0] * p["gain"] + p["bias"]
    if op in ("lowpass", "highpass", "bandpass"):
        cutoff = p["cutoff"] * (config.pitch / 220) ** p["keytrack"]
        return _biquad(inputs[0], op, cutoff, p["q"], sr)
    if op == "slew":
        a = math.exp(-2 * np.pi * min(p["cutoff"], 0.45 * sr) / sr)
        return signal.lfilter([1 - a], [1, -a], inputs[0])
    if op == "resonator":
        frequency = np.clip(config.pitch * p["ratio"], 10, 0.45 * sr)
        r = math.exp(-math.log(1000) / (p["decay"] * sr))
        y = signal.sosfilt([[1 - r, 0, -(1 - r), 1,
                             -2 * r * math.cos(2 * np.pi * frequency / sr), r * r]], inputs[0])
        return (1 - p["mix"]) * inputs[0] + p["mix"] * y
    if op == "delay":
        delay = p["time"] + (p["depth"] * inputs[1] if len(inputs) > 1 else 0)
        delay = np.clip(delay, 1 / sr, 0.5)
        position = np.arange(n) - delay * sr
        y = np.interp(position, np.arange(n), inputs[0], left=0, right=0)
        return (1 - p["mix"]) * inputs[0] + p["mix"] * y
    if op == "comb":
        seconds = 1 / (config.pitch * p["ratio"]) if p["tuned"] else p["time"]
        delay = max(1, round(seconds * sr))
        y = _sparse_comb(inputs[0], delay, p["feedback"]) * (1 - abs(p["feedback"]))
        return (1 - p["mix"]) * inputs[0] + p["mix"] * y
    if op == "allpass":
        delay = max(1, round(p["time"] * sr))
        delayed = np.zeros(n)
        if delay < n:
            delayed[delay:] = inputs[0][:-delay]
        return _sparse_comb(delayed - p["feedback"] * inputs[0], delay, p["feedback"])
    raise RenderError(f"operation {op!r} has no implementation")


def render(genome: Mapping[str, Any], config: RenderConfig | None = None) -> RenderResult:
    """Validate, render, diagnose, and bound one mono note from initial rest."""
    config = config or RenderConfig()
    if not isinstance(config, RenderConfig):
        raise RenderError("config must be a RenderConfig")
    config.validate()
    g = normalize_genome(genome)
    active = active_node_indices(g)
    output_samples = round(config.duration * config.sample_rate)
    n = output_samples * config.oversample
    sr = config.sample_rate * config.oversample
    if n * len(active) > MAX_NODE_SAMPLES:
        raise RenderError(f"render exceeds {MAX_NODE_SAMPLES:,} active node-sample budget")
    weighted = sum(NODE_SPECS[g["nodes"][i]["op"]].cost for i in active) * n
    if weighted > MAX_WEIGHTED_SAMPLES:
        raise RenderError(f"render exceeds {MAX_WEIGHTED_SAMPLES:,} weighted operation budget")
    t = np.arange(n, dtype=np.float64) / sr
    values: dict[int, np.ndarray] = {}
    node_clipped = 0
    node_peaks: list[dict[str, Any]] = []
    for index in active:
        node = g["nodes"][index]
        p = node["params"]
        inputs = [values[j] for j in node["inputs"]]
        rng = _rng(g["seed"], config.seed, index, int(p.get("seed_offset", 0)))
        with np.errstate(over="raise", invalid="raise", divide="raise"):
            try:
                y = np.asarray(_node(node["op"], p, inputs, config, n, sr, t, rng), dtype=np.float64)
            except (FloatingPointError, OverflowError, ValueError) as exc:
                raise RenderError(f"node {index} {node['op']} failed: {exc}") from exc
        if y.shape != (n,) or not np.all(np.isfinite(y)):
            raise RenderError(f"node {index} {node['op']} produced nonfinite or malformed samples")
        peak = float(np.max(np.abs(y)))
        clipped = int(np.count_nonzero(np.abs(y) > NODE_GUARD))
        node_clipped += clipped
        node_peaks.append({"node": index, "op": node["op"], "peak": peak, "guarded_samples": clipped})
        values[index] = np.clip(y, -NODE_GUARD, NODE_GUARD) if clipped else y
    raw = values[g["output"]] * g["gain"] * config.velocity
    raw_peak = float(np.max(np.abs(raw)))
    raw_rms = float(np.sqrt(np.mean(raw * raw)))
    raw_dc = float(np.mean(raw))
    # 12 Hz high-pass removes DC before the output limiter. It is causal and
    # resets for each note; post-filter means are measured rather than assumed.
    dc_pole = math.exp(-2 * np.pi * 12 / sr)
    cleaned = signal.lfilter([(1 + dc_pole) / 2, -(1 + dc_pole) / 2], [1, -dc_pole], raw)
    # A transparent soft knee protects output while exposing the intervention.
    magnitude = np.abs(cleaned)
    limited = magnitude > 0.75
    y = np.where(limited, np.sign(cleaned) * (0.75 + 0.23 * np.tanh((magnitude - 0.75) / 0.23)), cleaned)
    if config.oversample > 1:
        y = signal.resample_poly(y, 1, config.oversample, window=("kaiser", 8.6))[:output_samples]
    # Decimation can ring above the limiter bound, so perform a final bounded
    # clip and record it separately. This is never used to conceal NaN output.
    post_clipped = int(np.count_nonzero(np.abs(y) > OUTPUT_LIMIT))
    y = np.clip(y, -OUTPUT_LIMIT, OUTPUT_LIMIT)
    edge = min(round(0.003 * config.sample_rate), len(y) // 4)
    if edge:
        fade = np.linspace(0, 1, edge, endpoint=True)
        y[:edge] *= fade
        y[-edge:] *= fade[::-1]
    if not np.all(np.isfinite(y)):
        raise RenderError("output stage produced nonfinite samples")
    diagnostics = {
        "active_nodes": len(active), "total_nodes": len(g["nodes"]), "node_samples": n * len(active),
        "weighted_samples": weighted, "raw_peak": raw_peak, "raw_rms": raw_rms, "raw_dc": raw_dc,
        "prelimit_peak": float(np.max(magnitude)), "limited_fraction": float(np.mean(limited)),
        "node_guarded_samples": node_clipped,
        "node_guarded_fraction": node_clipped / max(1, n * len(active)),
        "post_resample_clipped_samples": post_clipped,
        "output_peak": float(np.max(np.abs(y))), "output_rms": float(np.sqrt(np.mean(y * y))),
        "output_dc": float(np.mean(y)), "finite": True, "node_peaks": node_peaks,
        "antialias": "polyblep-saw-pulse; finite-harmonic-triangle; optional-oversampling; nonlinear-aliasing-not-eliminated",
    }
    return RenderResult(np.asarray(y, dtype=np.float64), config.sample_rate, diagnostics, config, genome_id(g))
