"""Strictly reproduce every retained search probe, preview, phrase note and WAV."""
from __future__ import annotations

import argparse
from collections import Counter
from dataclasses import asdict
import hashlib
from pathlib import Path
import sys
import time
import wave

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import numpy as np
from ecosound.analysis import analyze
from ecosound.archive import verify_archive
from ecosound.audio import pcm16
from ecosound.dsp import RenderConfig, render
from ecosound.genome import active_node_indices
from ecosound.storage import array_hash, environment_info, file_hash, read_json, source_manifest, write_json


def compare_wav(path, samples, sample_rate):
    with wave.open(str(path), "rb") as handle:
        if (handle.getnchannels(), handle.getsampwidth(), handle.getframerate(), handle.getnframes()) != (1, 2, sample_rate, len(samples)):
            raise ValueError(f"WAV header differs from provenance: {path.name}")
        if handle.readframes(handle.getnframes()) != pcm16(samples).tobytes():
            raise ValueError(f"WAV PCM payload differs from deterministic rendering: {path.name}")


def qualify(directory):
    started = time.perf_counter()
    directory = Path(directory)
    before = source_manifest()
    integrity = verify_archive(directory, rerender=0)
    if not integrity["passed"]:
        raise ValueError("Archive integrity failed: " + "; ".join(integrity["errors"]))
    index = read_json(directory / "index.json")
    if not 1 <= len(index["instruments"]) <= 128:
        raise ValueError("Archive audit requires 1-128 retained instruments")
    rows, errors, operations, digest = [], [], Counter(), hashlib.sha256()
    search_count = phrase_count = responsive = 0
    for brief in index["instruments"]:
        identifier = brief["id"]
        row = {"id": identifier, "name": brief["name"], "passed": False}
        try:
            record = read_json(directory / "instruments" / f"{identifier}.json")
            genome = record["genome"]
            row["search_probes"] = []
            for probe in record["search_probes"]:
                result = render(genome, RenderConfig(**probe["render_config"]))
                if result.audio_hash != probe["audio_hash"]:
                    raise ValueError("Search probe float64 hash differs")
                row["search_probes"].append(result.audio_hash)
                search_count += 1
                digest.update(result.audio_hash.encode("ascii"))
            preview = record["provenance"]["preview"]
            result = render(genome, RenderConfig(**preview["config"]))
            if result.audio_hash != preview["float64_sha256"]:
                raise ValueError("Preview float64 hash differs")
            compare_wav(directory / "audio" / f"{identifier}.wav", result.samples, result.sample_rate)
            row["preview_hash"], row["preview_diagnostics"] = result.audio_hash, result.diagnostics
            digest.update(result.audio_hash.encode("ascii"))
            phrase, pieces, phrase_hashes = record["provenance"]["phrase"], [], []
            rate = None
            for note in phrase["notes"]:
                result = render(genome, RenderConfig(**note["config"]))
                if result.audio_hash != note["float64_sha256"]:
                    raise ValueError("Phrase note float64 hash differs")
                if rate is not None and rate != result.sample_rate:
                    raise ValueError("Phrase note sample rates differ")
                rate = result.sample_rate
                pieces.extend((result.samples, np.zeros(round(phrase["gap_seconds"] * rate))))
                phrase_hashes.append(result.audio_hash)
                phrase_count += 1
                digest.update(result.audio_hash.encode("ascii"))
            samples = np.concatenate(pieces)
            if array_hash(samples) != phrase["float64_sha256"]:
                raise ValueError("Concatenated phrase float64 hash differs")
            compare_wav(directory / "phrases" / f"{identifier}.wav", samples, rate)
            row["phrase_note_hashes"], row["phrase_hash"] = phrase_hashes, array_hash(samples)
            probes = []
            for pitch in (110., 220., 440.):
                config = RenderConfig(sample_rate=22050, duration=.6, gate=.35, pitch=pitch, velocity=.75, seed=0, oversample=2)
                result = render(genome, config)
                report = analyze(result.samples, config.sample_rate)
                probes.append({"config": asdict(config), "float64_sha256": result.audio_hash,
                               "viable": report["viable"], "rms": report["metrics"]["rms"],
                               "spectral_centroid_hz": report["metrics"]["spectral_centroid_hz"],
                               "dominant_frequency_hz": report["metrics"]["dominant_frequency_hz"]})
            low = render(genome, RenderConfig(sample_rate=22050, duration=.6, gate=.35, pitch=220., velocity=.25, seed=0, oversample=2))
            low_rms = float(np.sqrt(np.mean(low.samples * low.samples)))
            row["controlled_pitch_probes"] = probes
            row["distinct_pitch_hashes"] = len({p["float64_sha256"] for p in probes})
            row["high_low_velocity_rms_ratio"] = probes[1]["rms"] / low_rms if low_rms > 1e-15 else None
            responsive += row["distinct_pitch_hashes"] > 1
            operations.update(genome["nodes"][i]["op"] for i in active_node_indices(genome))
            row["passed"] = True
        except (ValueError, OSError, KeyError, TypeError, wave.Error, EOFError) as exc:
            row["error"] = str(exc)
            errors.append(f"{identifier}: {exc}")
        rows.append(row)
    after = source_manifest()
    if before != after:
        errors.append("Scientific source changed during qualification")
    return {"schema": "ecosound.archive-audio-qualification.v1", "passed": not errors,
            "archive": str(directory), "instrument_count": len(rows), "search_probe_count": search_count,
            "phrase_note_count": phrase_count, "pitch_responsive_count": responsive,
            "active_operation_counts": dict(operations), "ordered_render_sha256": digest.hexdigest(),
            "archive_manifest_sha256": file_hash(directory / "manifest.json"),
            "source": before, "source_after": after, "environment": environment_info(),
            "elapsed_s": time.perf_counter() - started, "integrity": integrity,
            "errors": errors, "instruments": rows,
            "scope": ["Strict float64 and PCM payload reproduction in this numerical runtime.",
                      "Different pitch hashes demonstrate a response, not accurate musical pitch tracking.",
                      "Velocity includes the global output gain; its response is not evidence of evolved expressive control.",
                      "Automated viability does not establish subjective sound quality."]}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archive", type=Path)
    parser.add_argument("--output", type=Path, default=Path("evidence/archive_audio_qualification.json"))
    args = parser.parse_args(argv)
    report = qualify(args.archive)
    write_json(args.output, report)
    print(f"Audio qualification: {report['instrument_count']} instruments, {report['search_probe_count']} search probes, {report['phrase_note_count']} phrase notes; passed={report['passed']}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
