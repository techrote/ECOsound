"""Versioned, bounded, inspectable synthesis graphs.

All ports share one signal domain: mono float samples at the render sample rate.
Connections point strictly backwards, making execution order part of the format.
Feedback exists only inside explicitly stable, delayed primitives.
"""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import math
from typing import Any, Mapping, Sequence

SCHEMA_VERSION = "ecosound.genome.v1"
MAX_NODES = 32
MAX_SEED = (1 << 63) - 1


class GenomeError(ValueError):
    """The genotype is outside the public graph contract."""


@dataclass(frozen=True)
class ParamSpec:
    low: float
    high: float
    default: float
    scale: str = "linear"
    integer: bool = False


@dataclass(frozen=True)
class NodeSpec:
    name: str
    min_inputs: int
    max_inputs: int
    params: Mapping[str, ParamSpec]
    category: str
    cost: float = 1.0


def _p(low: float, high: float, default: float, log: bool = False, integer: bool = False) -> ParamSpec:
    return ParamSpec(low, high, default, "log" if log else "linear", integer)


_osc = {
    "ratio": _p(0.125, 16, 1, True),
    "detune": _p(-100, 100, 0),
    "phase": _p(0, 1, 0),
    "fm": _p(0, 8, 0),
}
_filter = {
    "cutoff": _p(30, 16000, 1600, True),
    "q": _p(0.25, 12, 0.7071067811865476, True),
    "keytrack": _p(0, 1, 0),
}

NODE_SPECS: dict[str, NodeSpec] = {
    "sine": NodeSpec("sine", 0, 1, dict(_osc), "source"),
    "triangle": NodeSpec("triangle", 0, 1, dict(_osc), "source", 2),
    "saw": NodeSpec("saw", 0, 1, dict(_osc), "source", 2),
    "pulse": NodeSpec("pulse", 0, 1, {**_osc, "width": _p(0.05, 0.95, 0.5)}, "source", 2),
    "noise": NodeSpec("noise", 0, 0, {"color": _p(-1, 1, 0), "seed_offset": _p(0, 65535, 0, integer=True)}, "source"),
    "impulse": NodeSpec("impulse", 0, 0, {"rate": _p(0, 80, 0), "width": _p(1, 32, 1, integer=True)}, "source"),
    "lfo": NodeSpec("lfo", 0, 0, {"rate": _p(0.05, 40, 3, True), "phase": _p(0, 1, 0)}, "modulator"),
    "hold": NodeSpec("hold", 0, 0, {"rate": _p(0.2, 200, 8, True), "smooth": _p(0, 1, 0.15), "seed_offset": _p(0, 65535, 0, integer=True)}, "modulator"),
    "chaos": NodeSpec("chaos", 0, 0, {"rate": _p(10, 4000, 700, True), "r": _p(3.55, 3.999, 3.91), "initial": _p(0.01, 0.99, 0.3123)}, "source", 3),
    "env": NodeSpec("env", 0, 0, {"attack": _p(0.0005, 1, 0.01, True), "decay": _p(0.003, 2, 0.16, True), "sustain": _p(0, 1, 0.6), "release": _p(0.003, 3, 0.2, True), "curve": _p(0.25, 4, 1, True)}, "modulator"),
    "decay": NodeSpec("decay", 0, 0, {"time": _p(0.005, 3, 0.18, True), "curve": _p(0.4, 3, 1, True)}, "modulator"),
    "add": NodeSpec("add", 2, 2, {"balance": _p(0, 1, 0.5)}, "operator"),
    "mul": NodeSpec("mul", 2, 2, {"depth": _p(0, 1, 1), "bias": _p(0, 1, 0)}, "operator"),
    "mix": NodeSpec("mix", 2, 2, {"balance": _p(0, 1, 0.5), "invert": _p(0, 1, 0, integer=True)}, "operator"),
    "fm": NodeSpec("fm", 1, 1, {"ratio": _p(0.125, 16, 1, True), "index": _p(0, 16, 2), "phase": _p(0, 1, 0)}, "oscillator", 2),
    "pm": NodeSpec("pm", 1, 1, {"ratio": _p(0.125, 16, 1, True), "index": _p(0, 16, 2), "phase": _p(0, 1, 0)}, "oscillator", 2),
    "fold": NodeSpec("fold", 1, 1, {"drive": _p(0.25, 12, 2, True), "bias": _p(-1, 1, 0)}, "nonlinear"),
    "drive": NodeSpec("drive", 1, 1, {"drive": _p(0.25, 12, 2, True), "bias": _p(-1, 1, 0)}, "nonlinear"),
    "quantize": NodeSpec("quantize", 1, 1, {"levels": _p(2, 256, 16, True, integer=True), "mix": _p(0, 1, 1)}, "nonlinear"),
    "rectify": NodeSpec("rectify", 1, 1, {"amount": _p(0, 1, 1)}, "nonlinear"),
    "scale": NodeSpec("scale", 1, 1, {"gain": _p(-3, 3, 1), "bias": _p(-1, 1, 0)}, "operator"),
    "lowpass": NodeSpec("lowpass", 1, 1, dict(_filter), "filter", 2),
    "highpass": NodeSpec("highpass", 1, 1, dict(_filter), "filter", 2),
    "bandpass": NodeSpec("bandpass", 1, 1, dict(_filter), "filter", 2),
    "slew": NodeSpec("slew", 1, 1, {"cutoff": _p(0.5, 10000, 150, True)}, "filter"),
    "resonator": NodeSpec("resonator", 1, 1, {"ratio": _p(0.125, 24, 1, True), "decay": _p(0.008, 2.5, 0.3, True), "mix": _p(0, 1, 1)}, "resonator", 2),
    "delay": NodeSpec("delay", 1, 2, {"time": _p(0.0001, 0.4, 0.047, True), "depth": _p(0, 0.08, 0.003), "mix": _p(0, 1, 0.5)}, "time", 2),
    "comb": NodeSpec("comb", 1, 1, {"time": _p(0.0001, 0.3, 0.012, True), "feedback": _p(-0.97, 0.97, 0.72), "tuned": _p(0, 1, 1, integer=True), "ratio": _p(0.125, 16, 1, True), "mix": _p(0, 1, 0.8)}, "feedback", 2),
    "allpass": NodeSpec("allpass", 1, 1, {"time": _p(0.0001, 0.2, 0.008, True), "feedback": _p(-0.85, 0.85, 0.5)}, "time", 2),
}


def _real(value: Any, where: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise GenomeError(f"{where} must be a finite number")
    try:
        result = float(value)
    except (ValueError, OverflowError) as exc:
        raise GenomeError(f"{where} must be a finite number") from exc
    if not math.isfinite(result):
        raise GenomeError(f"{where} must be a finite number")
    return result


def _index(value: Any, low: int, high: int, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise GenomeError(f"{where} must be an integer in [{low}, {high}]")
    return value


def validate_genome(genome: Mapping[str, Any]) -> None:
    """Reject invalid graphs without repairing, running, or allocating audio."""
    if not isinstance(genome, dict):
        raise GenomeError("genome must be a JSON object")
    unknown = set(genome) - {"schema", "seed", "nodes", "output", "gain"}
    if unknown:
        raise GenomeError(f"unknown genome fields: {sorted(map(str, unknown))}")
    if genome.get("schema") != SCHEMA_VERSION:
        raise GenomeError(f"schema must be {SCHEMA_VERSION!r}")
    _index(genome.get("seed", 0), 0, MAX_SEED, "seed")
    gain = _real(genome.get("gain", 0.35), "gain")
    if not 0.01 <= gain <= 2:
        raise GenomeError("gain must be in [0.01, 2]")
    nodes = genome.get("nodes")
    if not isinstance(nodes, list) or not 1 <= len(nodes) <= MAX_NODES:
        raise GenomeError(f"nodes must contain 1..{MAX_NODES} node objects")
    _index(genome.get("output"), 0, len(nodes) - 1, "output")
    for i, node in enumerate(nodes):
        if not isinstance(node, dict) or set(node) - {"op", "inputs", "params"}:
            raise GenomeError(f"node {i} must contain only op, inputs, params")
        op = node.get("op")
        if not isinstance(op, str) or op not in NODE_SPECS:
            raise GenomeError(f"node {i}: unknown operation {op!r}")
        spec = NODE_SPECS[op]
        inputs = node.get("inputs", [])
        if not isinstance(inputs, list) or not spec.min_inputs <= len(inputs) <= spec.max_inputs:
            raise GenomeError(f"node {i} {op}: requires {spec.min_inputs}..{spec.max_inputs} inputs")
        for port, source in enumerate(inputs):
            _index(source, 0, i - 1, f"node {i} input {port}; cycles and forward references are forbidden")
        params = node.get("params", {})
        if not isinstance(params, dict) or set(params) - set(spec.params):
            raise GenomeError(f"node {i} {op}: unknown or invalid parameters")
        for key, ps in spec.params.items():
            value = _real(params.get(key, ps.default), f"node {i} parameter {key}")
            if not ps.low <= value <= ps.high or (ps.integer and value != int(value)):
                qualifier = "integer " if ps.integer else ""
                raise GenomeError(f"node {i} {key} must be {qualifier}in [{ps.low}, {ps.high}]")


def make_node(op: str, inputs: Sequence[int] = (), params: Mapping[str, float] | None = None) -> dict[str, Any]:
    """Construct a node with every default explicit (graph validation is separate)."""
    if op not in NODE_SPECS:
        raise GenomeError(f"unknown operation {op!r}")
    spec = NODE_SPECS[op]
    supplied = dict(params or {})
    if set(supplied) - set(spec.params):
        raise GenomeError(f"unknown {op} parameter(s): {sorted(set(supplied) - set(spec.params))}")
    values: dict[str, int | float] = {}
    for key, ps in spec.params.items():
        value = _real(supplied.get(key, ps.default), key)
        if not ps.low <= value <= ps.high or (ps.integer and value != int(value)):
            raise GenomeError(f"{op}.{key} outside its parameter bounds")
        values[key] = int(value) if ps.integer else value
    return {"op": op, "inputs": list(inputs), "params": values}


def normalize_genome(genome: Mapping[str, Any]) -> dict[str, Any]:
    validate_genome(genome)
    return {
        "schema": SCHEMA_VERSION,
        "seed": genome.get("seed", 0),
        "nodes": [make_node(n["op"], n.get("inputs", []), n.get("params", {})) for n in genome["nodes"]],
        "output": genome["output"],
        "gain": float(genome.get("gain", 0.35)),
    }


def canonical_json(genome: Mapping[str, Any]) -> str:
    return json.dumps(normalize_genome(genome), sort_keys=True, separators=(",", ":"), allow_nan=False)


def genome_id(genome: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_json(genome).encode("utf-8")).hexdigest()


def active_node_indices(genome: Mapping[str, Any]) -> list[int]:
    validate_genome(genome)
    active: set[int] = set()
    pending = [genome["output"]]
    while pending:
        i = pending.pop()
        if i not in active:
            active.add(i)
            pending.extend(genome["nodes"][i].get("inputs", []))
    return sorted(active)


def graph_manifest(genome: Mapping[str, Any]) -> dict[str, Any]:
    g = normalize_genome(genome)
    active = set(active_node_indices(g))
    depths: dict[int, int] = {}
    nodes, edges = [], []
    for i, node in enumerate(g["nodes"]):
        depths[i] = 0 if not node["inputs"] else 1 + max(depths[j] for j in node["inputs"])
        nodes.append({"id": i, "op": node["op"], "category": NODE_SPECS[node["op"]].category,
                      "params": node["params"], "active": i in active, "depth": depths[i]})
        edges.extend({"source": source, "target": i, "port": port, "active": i in active}
                     for port, source in enumerate(node["inputs"]))
    return {"schema": "ecosound.graph.v1", "genome_id": genome_id(g), "nodes": nodes,
            "edges": edges, "output": g["output"], "active_nodes": len(active)}


def _make(nodes: list[dict[str, Any]], seed: int = 0, gain: float = 0.55) -> dict[str, Any]:
    return normalize_genome({"schema": SCHEMA_VERSION, "seed": seed, "nodes": nodes,
                             "output": len(nodes) - 1, "gain": gain})


def default_genome(seed: int = 0) -> dict[str, Any]:
    return _make([make_node("sine"), make_node("env"), make_node("mul", [0, 1])], seed)


def example_genomes() -> dict[str, dict[str, Any]]:
    """Explicit baseline fixtures, not claimed as machine-discovered instruments."""
    return {
        "sine_envelope": default_genome(11),
        "subtractive": _make([make_node("saw"), make_node("lowpass", [0]),
                               make_node("env"), make_node("mul", [1, 2])], 23),
        "phase_bell": _make([make_node("sine", params={"ratio": 2.713}),
                              make_node("decay", params={"time": 0.16}), make_node("mul", [0, 1]),
                              make_node("pm", [2], {"index": 5}), make_node("decay", params={"time": 0.4}),
                              make_node("mul", [3, 4])], 31),
        "noise_membrane": _make([make_node("noise"), make_node("decay", params={"time": 0.12}),
                                  make_node("mul", [0, 1]), make_node("resonator", [2], {"decay": 0.08,"mix": 0.7})], 43, 1.2),
        "comb_pluck": _make([make_node("noise"), make_node("decay", params={"time": 0.025}),
                              make_node("mul", [0, 1]), make_node("comb", [2], {"feedback": 0.94,"mix": 1})], 59, 1.5),
        "moving_fold": _make([make_node("lfo", params={"rate": 5.3}), make_node("sine", [0], {"fm": 0.4}),
                               make_node("fold", [1], {"drive": 3.7}), make_node("env"), make_node("mul", [2, 3])], 61),
        "grain_delay": _make([make_node("hold", params={"rate": 72}), make_node("sine", [0], {"fm": 2.1}),
                               make_node("lfo", params={"rate": 2.7}), make_node("delay", [1, 2]),
                               make_node("env"), make_node("mul", [3, 4])], 73),
        "chaotic_body": _make([make_node("chaos"), make_node("bandpass", [0], {"cutoff": 1200,"q": 2.2}),
                                make_node("decay", params={"time": 0.3}), make_node("mul", [1, 2])], 89),
    }
