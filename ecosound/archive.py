"""Curate campaign descendants into an independently usable population."""
from __future__ import annotations
from collections import Counter
from copy import deepcopy
from dataclasses import asdict
import hashlib
import gzip
import html
import json
from pathlib import Path
import shutil
import wave
from typing import Any
import numpy as np
from .analysis import DESCRIPTOR_NAMES, analyze, compact_visuals
from .audio import concatenate_reel, pcm16, read_wav, render_phrase, write_wav
from .dsp import RenderConfig, render
from .genome import active_node_indices, genome_id, graph_manifest, validate_genome
from .storage import array_hash, environment_info, file_hash, read_json, source_manifest, write_json

ARCHIVE_SCHEMA = "ecosound.archive.v1"


def _campaign(path: Path) -> tuple[dict, list[dict], dict[str, dict]]:
    summary = read_json(path / "summary.json")
    checkpoint = read_json(path / "checkpoint.json")
    state = checkpoint.get("state", checkpoint)
    archive = state["archive"]
    rows = list(archive.values()) if isinstance(archive, dict) else archive
    ancestors = {}
    lineage_path = path / "lineage.jsonl"
    if not lineage_path.exists():
        lineage_path = path / "lineage.jsonl.gz"
    opener = gzip.open if lineage_path.suffix == ".gz" else open
    with opener(lineage_path, "rt", encoding="utf-8") as handle:
        for line in handle:
            if line.strip():
                record = json.loads(line)
                ancestors[record["id"]] = record
    for row in rows:
        row.update(campaign=summary["name"], campaign_id=summary["campaign_id"],
                   campaign_path=path.as_posix(), campaign_config=summary["config"],
                   campaign_source=checkpoint.get("source", checkpoint.get("provenance", {})))
    return summary, rows, ancestors


def ancestry(record: dict, records: dict[str, dict]) -> list[dict]:
    """Complete reachable ancestry, ordered from founders through the child."""
    found, pending = {}, [record["id"]]
    while pending:
        key = pending.pop()
        if key in found:
            continue
        row = record if key == record["id"] else records.get(key)
        if row is None:
            raise ValueError(f"Missing ancestor {key} for {record['id']}")
        found[key] = {name: deepcopy(row.get(name)) for name in
                      ("id", "genome_id", "parents", "generation", "event", "quality", "descriptors", "cell", "archive_transition", "genome")}
        pending.extend(row.get("parents", []))
    return sorted(found.values(), key=lambda row: (row.get("generation") or 0, row["id"]))


def instrument_name(record: dict) -> str:
    d = record["descriptors"]
    ops = {record["genome"]["nodes"][i]["op"] for i in active_node_indices(record["genome"])}
    adjectives = (("Obsidian", "Velvet", "Basalt", "Hollow"), ("Copper", "Amber", "Moss", "Dusk"),
                  ("Glass", "Silver", "Wire", "Opal"), ("Needle", "Static", "Crystal", "Chrome"))
    code = int(record["genome_id"][:16], 16)
    adjective = adjectives[min(3, int(d["brightness"] * 4))][code % 4]
    if "comb" in ops:
        nouns = ("Lattice", "Trellis", "Echo", "Hive")
    elif "resonator" in ops:
        nouns = ("Chamber", "Membrane", "Bell", "Vessel")
    elif "pm" in ops or "fm" in ops:
        nouns = ("Cicada", "Relay", "Filament", "Choir")
    elif d["noise"] > 0.3:
        nouns = ("Dust", "Orchid", "Weather", "Thicket")
    elif d["impulsiveness"] > 0.65:
        nouns = ("Spark", "Knuckle", "Seed", "Droplet")
    else:
        nouns = ("Reed", "Current", "Animal", "Lung")
    return f"{adjective} {nouns[(code // 4) % 4]}"


def instrument_tags(record: dict) -> list[str]:
    ops = {record["genome"]["nodes"][i]["op"] for i in active_node_indices(record["genome"])}
    d, tags = record["descriptors"], []
    for op, label in (("comb", "delayed feedback"), ("resonator", "resonant"), ("fm", "frequency modulation"),
                      ("pm", "phase modulation"), ("chaos", "chaotic source"), ("hold", "sample and hold"),
                      ("fold", "wavefolding"), ("quantize", "quantized"), ("delay", "delay")):
        if op in ops:
            tags.append(label)
    tags.append("transient" if d["impulsiveness"] > 0.65 else "sustained" if d["impulsiveness"] < 0.3 else "shaped envelope")
    if d["noise"] > 0.35:
        tags.append("broadband")
    if d["harmonicity"] > 0.8:
        tags.append("periodic")
    if d["evolution"] > 0.45:
        tags.append("temporal motion")
    return tags


def _feature(record: dict) -> np.ndarray:
    from .genome import NODE_SPECS
    operations = {record["genome"]["nodes"][i]["op"] for i in active_node_indices(record["genome"])}
    return np.asarray([record["descriptors"][name] for name in DESCRIPTOR_NAMES] +
                      [0.18 if op in operations else 0.0 for op in sorted(NODE_SPECS)], dtype=float)


def diverse_order(records: list[dict]) -> list[dict]:
    if not records:
        return []
    records = sorted(records, key=lambda row: row["genome_id"])
    features = np.array([_feature(row) for row in records])
    qualities = np.array([row["quality"] for row in records])
    distances = np.full(len(records), np.inf)
    available = np.ones(len(records), dtype=bool)
    chosen, order = int(np.argmax(qualities)), []
    for _ in records:
        order.append(records[chosen])
        available[chosen] = False
        distances = np.minimum(distances, np.linalg.norm(features - features[chosen], axis=1))
        priority = distances * (0.65 + 0.35 * qualities)
        priority[~available] = -1
        chosen = int(np.argmax(priority))
    return order


def visual_summary(instrument: dict) -> str:
    name, identifier = html.escape(instrument["name"]), html.escape(instrument["id"])
    waveform = instrument["visuals"]["waveform"]
    lines = []
    for i, (low, high) in enumerate(waveform):
        x = 45 + i / max(1, len(waveform) - 1) * 870
        lines.append(f'<path d="M{x:.2f},{235-high*100:.2f}V{235-low*100:.2f}"/>')
    bars = []
    for i, key in enumerate(DESCRIPTOR_NAMES):
        y, value = 355 + i * 35, instrument["descriptors"][key]
        bars.append(f'<text x="45" y="{y}" fill="#a7b5b2">{key}</text><rect x="190" y="{y-12}" width="{value*550:.2f}" height="14" rx="3" fill="#72dbc4"/><text x="765" y="{y}">{value:.3f}</text>')
    active = instrument["graph"]["active_nodes"]
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="960" height="620" viewBox="0 0 960 620">
<rect width="960" height="620" fill="#101816"/>
<g font-family="sans-serif" fill="#f0eee5"><text x="45" y="50" font-size="16" fill="#72dbc4">ECOSOUND / GENESIS 001</text>
<text x="45" y="102" font-size="36">{name}</text><text x="45" y="132" font-size="14" fill="#a7b5b2">{identifier} · generation {instrument['generation']} · {active} active nodes</text>
<g stroke="#72dbc4" stroke-width="2">{''.join(lines)}</g>
<text x="45" y="317" font-size="13" fill="#a7b5b2">SEARCH PHENOTYPE / computational descriptors, not aesthetic ratings</text>
<g font-size="15">{''.join(bars)}</g>
<text x="45" y="570" font-size="13" fill="#a7b5b2">{html.escape(' · '.join(instrument['tags'])[:120])}</text>
<text x="45" y="595" font-size="12" fill="#a7b5b2">Bounded and reproducible in cloud execution. Owner listening pending.</text></g></svg>'''


def build_instrument(record: dict, destination: Path, ancestors: dict[str, dict],
                     sample_rate: int = 44100, oversample: int = 2,
                     url_prefix: str = "/archive") -> dict:
    genome = record["genome"]
    validate_genome(genome)
    gid = genome_id(genome)
    identifier = f"eco-{gid[:12]}"
    config = RenderConfig(sample_rate=sample_rate, duration=2.4, pitch=220.0,
                          velocity=0.8, gate=1.45, seed=0, oversample=oversample)
    result = render(genome, config)
    analysis = analyze(result.samples, sample_rate)
    if not analysis["viable"] or analysis["metrics"]["ac_rms"] < 1e-4:
        raise ValueError("audition preview failed technical viability: " + ", ".join(analysis["reasons"]))
    phrase, phrase_provenance = render_phrase(genome, sample_rate, 0, oversample)
    position, probe_reports = 0, []
    for note in phrase_provenance["notes"]:
        frames = round(note["config"]["duration"] * sample_rate)
        probe = analyze(phrase[position:position + frames], sample_rate)
        probe_reports.append(probe)
        if not probe["viable"] or probe["metrics"]["ac_rms"] < 1e-5:
            raise ValueError("audition phrase note failed technical viability")
        position += frames + round(0.08 * sample_rate)
    audio_path, phrase_path = destination / "audio" / f"{identifier}.wav", destination / "phrases" / f"{identifier}.wav"
    preview_wav = write_wav(audio_path, result.samples, sample_rate)
    phrase_wav = write_wav(phrase_path, phrase, sample_rate)
    instrument = {
        "schema": "ecosound.instrument.v1", "id": identifier, "name": instrument_name(record),
        "candidate_id": record["id"], "genome_id": gid, "genome_hash": gid, "genome": genome,
        "generation": record["generation"], "campaign": record.get("campaign", "interactive"),
        "campaign_id": record.get("campaign_id"), "parents": record.get("parents", []),
        "event": record.get("event", {}), "lineage": ancestry(record, ancestors),
        "descriptors": record["descriptors"], "metrics": record["metrics"], "quality": record["quality"],
        "quality_components": record.get("quality_components", {}), "search_probes": record.get("probes", []),
        "audition_analysis": analysis, "phrase_analysis": probe_reports,
        "graph": graph_manifest(genome), "tags": instrument_tags(record),
        "audio_url": f"{url_prefix}/audio/{identifier}.wav", "phrase_url": f"{url_prefix}/phrases/{identifier}.wav",
        "genome_url": f"{url_prefix}/genomes/{identifier}.json", "record_url": f"{url_prefix}/instruments/{identifier}.json",
        "visual_url": f"{url_prefix}/visuals/{identifier}.svg", "visuals": compact_visuals(result.samples, sample_rate, 160),
        "provenance": {"environment": environment_info(), "source": source_manifest(),
                       "preview": {"config": asdict(config), "float64_sha256": array_hash(result.samples),
                                   "diagnostics": result.diagnostics, "wav": preview_wav},
                       "phrase": {**phrase_provenance, "wav": phrase_wav},
                       "campaign_config": record.get("campaign_config"), "campaign_source": record.get("campaign_source")},
        "qualification": {"numerical": "passed", "phrase_notes": len(probe_reports),
                          "human_listened": False, "classification": "heuristic"},
    }
    write_json(destination / "genomes" / f"{identifier}.json", genome)
    write_json(destination / "instruments" / f"{identifier}.json", instrument)
    visual_path = destination / "visuals" / f"{identifier}.svg"
    visual_path.parent.mkdir(parents=True, exist_ok=True)
    visual_path.write_text(visual_summary(instrument), encoding="utf-8")
    return instrument


def curate(campaign_paths: list[Path], destination: Path, count: int = 48,
           sample_rate: int = 44100, oversample: int = 2) -> dict:
    if not 1 <= count <= 128:
        raise ValueError("curation count must be in [1, 128]")
    destination = Path(destination)
    if (destination / "index.json").exists():
        raise ValueError("archive already exists; choose a new output directory to preserve this population")
    summaries, candidates, all_ancestors = [], {}, {}
    sources = set()
    for path in campaign_paths:
        summary, rows, ancestors = _campaign(Path(path))
        sources.add(summary.get("provenance", {}).get("source", {}).get("sha256"))
        if len(sources) > 1:
            raise ValueError("Campaigns use different scientific source versions; curate each source generation separately")
        summaries.append(summary)
        for candidate_id, ancestor in ancestors.items():
            previous = all_ancestors.get(candidate_id)
            if previous is not None and (previous.get("genome_id") != ancestor.get("genome_id") or previous.get("genome") != ancestor.get("genome")):
                raise ValueError(f"Campaigns reuse candidate ID {candidate_id} for different genomes")
            all_ancestors[candidate_id] = ancestor
        for row in rows:
            active = active_node_indices(row["genome"])
            active_ops = {row["genome"]["nodes"][i]["op"] for i in active}
            if row.get("generation", 0) < 1 or not row.get("parents") or row.get("quality", 0) < 0.45:
                continue
            if len(active) < 3 or not active_ops.intersection({"sine", "triangle", "saw", "pulse", "noise", "impulse", "chaos", "fm", "pm"}):
                continue
            gid = row["genome_id"]
            if gid not in candidates or row["quality"] > candidates[gid]["quality"]:
                candidates[gid] = row
    instruments, rejected, names = [], [], set()
    for row in diverse_order(list(candidates.values())):
        try:
            instrument = build_instrument(row, destination, all_ancestors, sample_rate, oversample)
        except (ValueError, FloatingPointError) as exc:
            rejected.append({"candidate_id": row["id"], "genome_id": row["genome_id"], "reason": str(exc)})
            continue
        if instrument["name"] in names:
            instrument["name"] += f" {instrument['genome_id'][:4].upper()}"
            write_json(destination / "instruments" / f"{instrument['id']}.json", instrument)
            (destination / "visuals" / f"{instrument['id']}.svg").write_text(visual_summary(instrument), encoding="utf-8")
        names.add(instrument["name"])
        instrument["featured"] = len(instruments) < 8
        instrument["tour"] = len(instruments) < 20
        instruments.append(instrument)
        if len(instruments) == count:
            break
    if not instruments:
        raise ValueError("no evolved candidate passed broad audition qualification")
    summary = {
        "instrument_count": len(instruments), "requested_count": count,
        "campaign_count": len(summaries), "evaluations": sum(s["evaluated"] for s in summaries),
        "candidate_pool": len(candidates), "audition_rejections": len(rejected),
        "min_generation": min(row["generation"] for row in instruments),
        "max_generation": max(row["generation"] for row in instruments),
        "active_node_range": [min(row["graph"]["active_nodes"] for row in instruments),
                              max(row["graph"]["active_nodes"] for row in instruments)],
        "unique_topologies": len({json.dumps([(n["op"], n["inputs"]) for n in row["genome"]["nodes"]], separators=(",", ":")) for row in instruments}),
        "descriptor_ranges": {key: [min(row["descriptors"][key] for row in instruments),
                                   max(row["descriptors"][key] for row in instruments)] for key in DESCRIPTOR_NAMES},
        "sample_rate": sample_rate, "oversample": oversample, "human_listened": False,
        "qualification": "Every preview and six phrase notes passed automated acoustic viability.",
    }
    return _finish_archive(destination, instruments, summary, summaries, rejected)


def _finish_archive(destination, instruments, summary, summaries, rejected):
    index_rows = []
    for instrument in instruments:
        brief = {key: value for key, value in instrument.items() if key not in
                 ("search_probes", "phrase_analysis", "provenance")}
        brief["lineage"] = [{key: value for key, value in row.items() if key != "genome"} for row in instrument["lineage"]]
        index_rows.append(brief)
    reels = {}
    for name, selection in (("five-minute", instruments[:8]), ("archive-tour", instruments[:20])):
        excerpts = [read_wav(destination / "audio" / f"{row['id']}.wav")[0] for row in selection]
        samples, times = concatenate_reel(excerpts, summary["sample_rate"], 0.6)
        wav = write_wav(destination / "reels" / f"{name}.wav", samples, summary["sample_rate"])
        segments = [{**timing, "id": row["id"], "name": row["name"]} for timing, row in zip(times, selection)]
        reel = {"audio_url": f"/archive/reels/{name}.wav", "wav": wav, "segments": segments}
        write_json(destination / "reels" / f"{name}.json", reel)
        reels[name] = reel
    index = {"schema": ARCHIVE_SCHEMA, "title": "ECOSOUND · Genesis population", "summary": summary,
             "instruments": index_rows, "campaigns": summaries, "reels": reels,
             "curation": {"method": "greedy farthest-point phenotype and operator diversity, weighted by technical quality",
                           "all_descendants": True, "failed_audition_candidates": rejected},
             "environment": environment_info(), "source": source_manifest()}
    write_json(destination / "index.json", index)
    write_json(destination / "curation.json", {"summary": summary, "rejections": rejected,
                                               "selected": [row["candidate_id"] for row in instruments]})
    manifest = {path.relative_to(destination).as_posix(): file_hash(path)
                for path in sorted(destination.rglob("*")) if path.is_file() and path.name != "manifest.json"}
    write_json(destination / "manifest.json", {"schema": "ecosound.files.v1", "sha256": manifest})
    return summary


def verify_archive(directory: Path, rerender: int = 8, tolerant: bool = False) -> dict:
    directory = Path(directory)
    if not 0 <= rerender <= 128:
        raise ValueError("rerender count must be in [0, 128]")
    index, manifest = read_json(directory / "index.json"), read_json(directory / "manifest.json")
    errors, reproduced, validated = [], [], 0
    root = directory.resolve()
    for name, expected in manifest["sha256"].items():
        path = (directory / name).resolve()
        if not path.is_relative_to(root):
            errors.append(f"manifest path escapes archive: {name}")
        elif not path.is_file() or file_hash(path) != expected:
            errors.append(f"missing or corrupted archive file: {name}")
    for row in index["instruments"]:
        try:
            validate_genome(row["genome"])
            gid = genome_id(row["genome"])
            if gid != row["genome_hash"]:
                raise ValueError("genome identity mismatch")
            full = read_json(directory / "instruments" / f"{row['id']}.json")
            if full["genome"] != row["genome"]:
                raise ValueError("index differs from independently exported instrument")
            ids = {ancestor["id"] for ancestor in full["lineage"]}
            if any(parent not in ids for ancestor in full["lineage"] for parent in ancestor["parents"]):
                raise ValueError("lineage is missing an ancestor")
            if not row["parents"] or row["generation"] < 1:
                raise ValueError("curated organism lacks evolutionary descent")
            validated += 1
        except (ValueError, OSError, KeyError, TypeError) as exc:
            errors.append(f"{row.get('id')}: {exc}")
            continue
        if len(reproduced) < rerender:
            try:
                preview = full["provenance"]["preview"]
                result = render(row["genome"], RenderConfig(**preview["config"]))
                exact = result.audio_hash == preview["float64_sha256"]
                original, original_rate = read_wav(directory / "audio" / f"{row['id']}.wav")
                current = pcm16(result.samples).astype(float) / 32767.0
                if current.shape != original.shape or original_rate != result.sample_rate:
                    raise ValueError("stored WAV shape or sample rate differs from provenance")
                peak_error = float(np.max(np.abs(current - original)))
                rms_error = float(np.sqrt(np.mean((current - original) ** 2)))
                equivalent = peak_error <= 2.0 / 32767.0 and rms_error <= 0.25 / 32767.0
                passed = exact or (tolerant and equivalent)
                reproduced.append({"id": row["id"], "exact_float64": exact, "pcm_peak_error": peak_error,
                                   "pcm_rms_error": rms_error, "passed": passed})
                if not passed:
                    errors.append(f"{row['id']}: deterministic rerender differs from stored provenance")
            except (ValueError, OSError, KeyError, TypeError, wave.Error, EOFError) as exc:
                errors.append(f"{row['id']}: rerender verification failed: {exc}")
                reproduced.append({"id": row["id"], "passed": False, "error": str(exc)})
    return {"schema": "ecosound.verification.v1", "passed": not errors,
            "files_checked": len(manifest["sha256"]), "genomes_validated": validated,
            "rerenders": reproduced, "errors": errors, "tolerant": tolerant,
            "environment": environment_info(), "source": source_manifest()}


def export_static(archive: Path, destination: Path) -> dict:
    archive, destination = Path(archive).resolve(), Path(destination).resolve()
    if destination == archive or destination.is_relative_to(archive) or archive.is_relative_to(destination):
        raise ValueError("static export and archive directories must not overlap")
    if destination.exists() and any(destination.iterdir()):
        raise ValueError("static export destination must be empty")
    report = verify_archive(archive, rerender=0)
    if not report["passed"]:
        raise ValueError("archive failed verification; static export refused")
    destination.mkdir(parents=True, exist_ok=True)
    shutil.copytree(archive, destination / "archive")
    for path in (Path(__file__).parent / "web").iterdir():
        if path.is_file():
            shutil.copy2(path, destination / path.name)
    (destination / "START.txt").write_text("From this directory run: python -m http.server 8765 --bind 127.0.0.1\nThen open http://127.0.0.1:8765\nAudio, genomes and graphs work offline. To evolve instruments, run the full ECOSOUND server.\n", encoding="utf-8")
    return {"output": str(destination), "instruments": report["genomes_validated"], "start": "python -m http.server 8765 --bind 127.0.0.1"}
