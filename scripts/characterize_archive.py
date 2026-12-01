#!/usr/bin/env python3
"""Measure retained instruments across independent pitch/velocity/gate probes.

This measures control response, not musical quality or fundamental-pitch accuracy.
No WAV files are written. Every rendered probe retains its audio hash and metrics.
"""
from __future__ import annotations

import argparse
import csv
from dataclasses import asdict
from pathlib import Path
import sys
import time

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from ecosound.analysis import analyze
from ecosound.dsp import RenderConfig, render
from ecosound.storage import environment_info, file_hash, read_json, source_manifest, write_json

COORDINATES = ("brightness", "noise", "evolution", "impulsiveness", "harmonicity")


def log_slope(xs, ys):
    pairs = [(x, y) for x, y in zip(xs, ys) if x > 0 and y > 0]
    if len(pairs) < 2:
        return None
    x, y = np.log2(np.asarray(pairs, dtype=float)).T
    return float(np.polyfit(x, y, 1)[0]) if np.ptp(x) > 0 else None


def characterize(archive: Path, output: Path, limit: int = 128,
                 sample_rate: int = 16000, oversample: int = 1):
    if not 1 <= limit <= 128:
        raise ValueError("limit must be between 1 and 128")
    if output.exists() and any(output.iterdir()):
        raise ValueError("Refusing to mix evidence with an existing nonempty output directory")
    output.mkdir(parents=True, exist_ok=True)
    index = read_json(archive / "index.json")
    source = source_manifest()
    started = time.perf_counter()
    definitions = [("pitch_velocity", pitch, velocity, 0.5)
                   for pitch in (55, 110, 220, 440, 880) for velocity in (0.25, 0.8)]
    definitions += [("velocity", 220, velocity, 0.5) for velocity in (0.1, 0.5, 1.0)]
    definitions += [("gate", 220, 0.8, gate) for gate in (0.12, 0.7)]
    summaries = []
    for item in index["instruments"][:limit]:
        probes = []
        for number, (kind, pitch, velocity, gate) in enumerate(definitions):
            config = RenderConfig(sample_rate=sample_rate, duration=0.8, pitch=pitch,
                                  velocity=velocity, gate=gate, seed=0, oversample=oversample)
            row = {"probe_index": number, "kind": kind, "config": asdict(config)}
            try:
                rendered = render(item["genome"], config)
                row.update(analysis=analyze(rendered.samples, rendered.sample_rate),
                           diagnostics=rendered.diagnostics, audio_hash=rendered.audio_hash,
                           tail_rms=float(np.sqrt(np.mean(rendered.samples[int(0.65 * sample_rate):] ** 2))))
            except Exception as error:
                row["error"] = f"{type(error).__name__}: {error}"
            probes.append(row)
        successful = [p for p in probes if "analysis" in p]
        high_pitch = [p for p in successful if p["kind"] == "pitch_velocity" and p["config"]["velocity"] == 0.8]
        velocity_rows = [p for p in successful if p["kind"] != "gate" and p["config"]["pitch"] == 220]
        gates = {p["config"]["gate"]: p["tail_rms"] for p in successful if p["kind"] == "gate"}
        summary = {
            "id": item["id"], "name": item["name"],
            "genome_id": item.get("genome_id", item.get("genome_hash")),
            "probe_count": len(probes), "rendered": len(successful),
            "analysis_viable": sum(p["analysis"]["viable"] for p in successful),
            "min_ac_rms": min((p["analysis"]["metrics"]["ac_rms"] for p in successful), default=0),
            "max_output_peak": max((p["analysis"]["metrics"]["peak"] for p in successful), default=0),
            "max_raw_peak": max((p["diagnostics"].get("raw_peak", 0) for p in successful), default=0),
            "max_node_guarded_fraction": max((p["diagnostics"].get("node_guarded_fraction", 0) for p in successful), default=0),
            "max_output_limited_fraction": max((p["diagnostics"].get("limited_fraction", 0) for p in successful), default=0),
            "dominant_bin_pitch_control_log_slope": log_slope(
                [p["config"]["pitch"] for p in high_pitch],
                [p["analysis"]["metrics"]["dominant_frequency_hz"] for p in high_pitch]),
            "rms_velocity_control_log_slope": log_slope(
                [p["config"]["velocity"] for p in velocity_rows],
                [p["analysis"]["metrics"]["rms"] for p in velocity_rows]),
            "descriptor_span": {key: max((p["analysis"]["descriptors"][key] for p in successful), default=0)
                                - min((p["analysis"]["descriptors"][key] for p in successful), default=0)
                                for key in COORDINATES},
            "short_gate_tail_rms": gates.get(0.12), "long_gate_tail_rms": gates.get(0.7),
            "rejections": [{"probe_index": p["probe_index"], "reasons": p.get("analysis", {}).get("reasons", [p.get("error")])}
                           for p in probes if "error" in p or not p["analysis"]["viable"]],
        }
        summaries.append(summary)
        write_json(output / "instruments" / f"{item['id']}.json", {
            "schema": "ecosound.control-response-instrument.v1", "summary": summary, "probes": probes})
        print(f"{item['name']}: {summary['analysis_viable']}/{len(probes)} viable probes", flush=True)
    if source_manifest() != source:
        raise RuntimeError("Scientific source changed during characterization; partial records are not a qualified report")
    report = {
        "schema": "ecosound.control-response.v1", "source": source, "environment": environment_info(),
        "script_sha256": file_hash(__file__), "archive_index_sha256": file_hash(archive / "index.json"),
        "probe_definitions": [{"kind": kind, "pitch_hz": pitch, "velocity": velocity, "gate_s": gate,
                               "duration_s": 0.8, "sample_rate": sample_rate, "oversample": oversample, "seed": 0}
                              for kind, pitch, velocity, gate in definitions],
        "summary": {
            "instruments": len(summaries), "probes": sum(s["probe_count"] for s in summaries),
            "rendered": sum(s["rendered"] for s in summaries),
            "analysis_viable": sum(s["analysis_viable"] for s in summaries),
            "all_probes_viable_instruments": sum(s["analysis_viable"] == s["probe_count"] for s in summaries),
            "internal_guard_instruments": sum(s["max_node_guarded_fraction"] > 0 for s in summaries),
            "output_limiter_instruments": sum(s["max_output_limited_fraction"] > 0 for s in summaries),
            "elapsed_seconds": time.perf_counter() - started,
        },
        "interpretation": [
            "Dominant-bin response is not fundamental-pitch accuracy: harmonic switching and noise can move the strongest bin.",
            "An RMS-versus-velocity slope near one is expected from global output gain; it does not prove evolved touch-sensitive timbre.",
            "Gate insensitivity is permitted when an evolved graph does not depend on an envelope.",
            "Post-output viability and raw/internal guard diagnostics are separate observations.",
            "These held-out probes establish bounded technical behavior only, with no human listening judgement.",
        ],
        "instruments": summaries,
    }
    write_json(output / "report.json", report)
    columns = ("id", "name", "analysis_viable", "probe_count", "min_ac_rms", "max_output_peak", "max_raw_peak",
               "max_node_guarded_fraction", "max_output_limited_fraction", "dominant_bin_pitch_control_log_slope",
               "rms_velocity_control_log_slope", "short_gate_tail_rms", "long_gate_tail_rms")
    with (output / "summary.csv").open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(summaries)
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", type=Path, default=Path("archive"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--limit", type=int, default=128)
    parser.add_argument("--sample-rate", type=int, default=16000)
    parser.add_argument("--oversample", type=int, choices=(1, 2, 4), default=1)
    args = parser.parse_args()
    result = characterize(args.archive, args.output, args.limit, args.sample_rate, args.oversample)
    print(result["summary"])
