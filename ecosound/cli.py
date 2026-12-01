"""Headless entry points. The GUI is optional for every scientific operation."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
from pathlib import Path
import random
import sys
import time
from typing import Any

from . import __version__
from .storage import environment_info, expand_record, load_genome, read_json, source_manifest, write_json


def _print(value: Any) -> None:
    print(json.dumps(value, indent=2, sort_keys=True, allow_nan=False))


def _render_config(args: argparse.Namespace):
    from .dsp import RenderConfig
    return RenderConfig(sample_rate=args.sample_rate, duration=args.duration,
                        pitch=args.pitch, velocity=args.velocity, gate=args.gate,
                        seed=args.seed, oversample=args.oversample)


def _render_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--sample-rate", type=int, default=44100)
    parser.add_argument("--duration", type=float, default=2.4)
    parser.add_argument("--pitch", type=float, default=220.0, help="fundamental control in Hz")
    parser.add_argument("--velocity", type=float, default=0.8)
    parser.add_argument("--gate", type=float, default=None, help="note-off time in seconds")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--oversample", type=int, choices=(1, 2, 4), default=2)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ecosound", description="Evolve, measure and explore bounded synthesizer graphs.")
    parser.add_argument("--version", action="version", version=f"ECOSOUND {__version__}")
    commands = parser.add_subparsers(dest="command", required=True)

    command = commands.add_parser("validate", help="validate an instrument or genome JSON")
    command.add_argument("genome", type=Path)

    command = commands.add_parser("examples", help="write named, explicitly hand-authored baseline fixtures")
    command.add_argument("--output", type=Path, required=True)

    command = commands.add_parser("render", help="deterministic mono WAV plus a provenance JSON sidecar")
    command.add_argument("genome", type=Path)
    command.add_argument("--output", "-o", type=Path, required=True)
    command.add_argument("--phrase", action="store_true", help="standard six-note pitch/velocity audition phrase")
    _render_args(command)

    command = commands.add_parser("analyze", aliases=["analyse"], help="measure a genome or a PCM16 WAV")
    command.add_argument("input", type=Path)
    command.add_argument("--output", type=Path)
    _render_args(command)

    command = commands.add_parser("mutate", help="produce reproducible children and mutation records")
    command.add_argument("genome", type=Path)
    command.add_argument("--output", type=Path, required=True)
    command.add_argument("--count", type=int, default=4)
    command.add_argument("--seed", type=int, default=7)
    command.add_argument("--mode", choices=("parameter", "topology"), default="topology")

    command = commands.add_parser("breed", help="recombine compatible subgraphs of two instruments")
    command.add_argument("a", type=Path)
    command.add_argument("b", type=Path)
    command.add_argument("--output", type=Path, required=True)
    command.add_argument("--seed", type=int, default=7)

    command = commands.add_parser("compare", help="compare measured phenotypes under identical probes")
    command.add_argument("a", type=Path)
    command.add_argument("b", type=Path)
    _render_args(command)

    command = commands.add_parser("campaign", help="run or resume deterministic quality-diversity search")
    command.add_argument("--output", type=Path, required=True)
    command.add_argument("--name", default=None)
    command.add_argument("--seed", type=int)
    command.add_argument("--evaluations", type=int, help="total budget, including a resumed prefix; new campaigns default to 512")
    command.add_argument("--mode", choices=("topology", "parameter", "novelty", "random", "map_elites"))
    command.add_argument("--target", choices=("any", "percussion", "sustained", "texture"))
    command.add_argument("--workers", type=int)
    command.add_argument("--bins", type=int, nargs=2)
    command.add_argument("--axes", nargs=2)
    command.add_argument("--sample-rate", type=int)
    command.add_argument("--duration", type=float)
    command.add_argument("--resume", action="store_true")

    command = commands.add_parser("curate", help="select, qualify and export a diverse owner audition archive")
    command.add_argument("--campaign", type=Path, action="append", required=True)
    command.add_argument("--output", type=Path, default=Path("archive"))
    command.add_argument("--count", type=int, default=48)
    command.add_argument("--sample-rate", type=int, default=44100)
    command.add_argument("--oversample", type=int, choices=(1, 2, 4), default=2)

    command = commands.add_parser("inspect", help="summarize an archive, instrument or campaign")
    command.add_argument("path", type=Path, nargs="?", default=Path("archive"))

    command = commands.add_parser("verify", help="verify archive hashes, genomes and deterministic rerenders")
    command.add_argument("--archive", type=Path, default=Path("archive"))
    command.add_argument("--rerender", type=int, default=8, help="number of representative previews to reproduce; 0 skips")
    command.add_argument("--output", type=Path)
    command.add_argument("--tolerant", action="store_true", help="accept bounded PCM differences for a different numerical platform")

    command = commands.add_parser("benchmark", help="measure rendering and complete evaluation throughput")
    command.add_argument("--repeats", type=int, default=16)
    command.add_argument("--output", type=Path)

    command = commands.add_parser("serve", help="launch the local browser laboratory")
    command.add_argument("--archive", type=Path, default=Path("archive"))
    command.add_argument("--workspace", type=Path, default=Path(".ecosound-local"))
    command.add_argument("--port", type=int, default=8765)
    command.add_argument("--no-browser", action="store_true")

    command = commands.add_parser("export", help="copy a standalone static lab and its audio population")
    command.add_argument("--archive", type=Path, default=Path("archive"))
    command.add_argument("--output", type=Path, required=True)
    return parser


def execute(args: argparse.Namespace) -> Any:
    from .analysis import analyze
    from .audio import read_wav, render_phrase, write_wav
    from .dsp import render
    from .genome import active_node_indices, example_genomes, genome_id, graph_manifest

    if args.command == "validate":
        genome = load_genome(args.genome)
        return {"valid": True, "genome_id": genome_id(genome), "nodes": len(genome["nodes"]),
                "active_nodes": len(active_node_indices(genome)), "graph": graph_manifest(genome)}
    if args.command == "examples":
        for name, genome in example_genomes().items():
            write_json(args.output / f"{name}.json", genome)
        return {"output": str(args.output), "fixtures": list(example_genomes()), "machine_discovered": False}
    if args.command == "render":
        genome = load_genome(args.genome)
        config = _render_config(args)
        config.validate()
        if args.phrase:
            samples, provenance = render_phrase(genome, args.sample_rate, args.seed, args.oversample)
        else:
            result = render(genome, config)
            samples, provenance = result.samples, result.provenance
        wav = write_wav(args.output, samples, args.sample_rate)
        report = {"schema": "ecosound.export.v1", "genome_id": genome_id(genome), "render": provenance,
                  "wav": wav, "analysis": analyze(samples, args.sample_rate),
                  "environment": environment_info(), "source": source_manifest()}
        write_json(args.output.with_suffix(".provenance.json"), report)
        return {"audio": str(args.output), "provenance": str(args.output.with_suffix('.provenance.json')), "wav": wav}
    if args.command in ("analyze", "analyse"):
        if args.input.suffix.lower() == ".wav":
            samples, sample_rate = read_wav(args.input)
        else:
            result = render(load_genome(args.input), _render_config(args))
            samples, sample_rate = result.samples, result.sample_rate
        report = analyze(samples, sample_rate)
        if args.output:
            write_json(args.output, report)
        return report
    if args.command in ("mutate", "breed"):
        from .evolution import crossover, mutate
        rng = random.Random(args.seed)
        if args.command == "mutate":
            if not 1 <= args.count <= 128:
                raise ValueError("child count must be in [1, 128]")
            parent = load_genome(args.genome)
            records = []
            for i in range(args.count):
                child, event = mutate(parent, rng, args.mode)
                record = {"schema": "ecosound.child.v1", "genome": child, "parents": [genome_id(parent)],
                          "event": event, "seed": args.seed, "index": i, "genome_id": genome_id(child)}
                write_json(args.output / f"child-{i + 1:02d}.json", record)
                records.append({key: value for key, value in record.items() if key != "genome"})
            return {"output": str(args.output), "children": records}
        a, b = load_genome(args.a), load_genome(args.b)
        child, event = crossover(a, b, rng)
        record = {"schema": "ecosound.child.v1", "genome": child, "parents": [genome_id(a), genome_id(b)],
                  "event": event, "seed": args.seed, "genome_id": genome_id(child)}
        write_json(args.output, record)
        return {"output": str(args.output), **{key: value for key, value in record.items() if key != "genome"}}
    if args.command == "compare":
        reports = [analyze(render(load_genome(path), _render_config(args)).samples, args.sample_rate) for path in (args.a, args.b)]
        deltas = {key: reports[1]["descriptors"][key] - value for key, value in reports[0]["descriptors"].items()}
        return {"a": reports[0], "b": reports[1], "descriptor_delta_b_minus_a": deltas}
    if args.command == "campaign":
        from .evolution import CampaignConfig, run_campaign
        settings = read_json(args.output / "checkpoint.json")["config"] if args.resume else {"name": args.output.name, "evaluations": 512}
        for name in ("name", "seed", "evaluations", "mode", "target", "workers", "bins", "axes", "sample_rate", "duration"):
            value = getattr(args, name)
            if value is not None:
                settings[name] = value
        config = CampaignConfig.from_dict(settings)
        if args.resume:
            for filename in ("checkpoint.json", "lineage.jsonl", "archive.json"):
                expand_record(args.output / filename)
        run_campaign(config, args.output, resume=args.resume)
        return read_json(args.output / "summary.json")
    if args.command == "curate":
        from .archive import curate
        return curate(args.campaign, args.output, args.count, args.sample_rate, args.oversample)
    if args.command == "inspect":
        path = args.path
        if path.is_dir():
            path = path / ("index.json" if (path / "index.json").exists() else "summary.json")
        data = read_json(path)
        if "instruments" in data:
            return {"summary": data.get("summary", {}), "instruments": [{key: row.get(key) for key in
                    ("id", "name", "generation", "campaign", "quality", "descriptors", "tags")} for row in data["instruments"]]}
        return data
    if args.command == "verify":
        from .archive import verify_archive
        report = verify_archive(args.archive, args.rerender, tolerant=args.tolerant)
        if args.output:
            write_json(args.output, report)
        if not report["passed"]:
            _print(report)
            raise ValueError("archive verification failed; see report above")
        return report
    if args.command == "benchmark":
        from .qualification import benchmark
        report = benchmark(args.repeats)
        if args.output:
            write_json(args.output, report)
        return report
    if args.command == "serve":
        from .server import serve
        serve(args.archive, args.workspace, args.port, open_browser=not args.no_browser)
        return None
    if args.command == "export":
        from .archive import export_static
        return export_static(args.archive, args.output)
    raise ValueError("unknown command")


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        value = execute(args)
        if value is not None:
            _print(value)
        return 0
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(f"ECOSOUND: {exc}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("ECOSOUND: interrupted; resume from the last completed campaign checkpoint.", file=sys.stderr)
        return 130
