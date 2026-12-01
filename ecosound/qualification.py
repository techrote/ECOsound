"""Reproducible workload definitions and observed throughput, not speed promises."""
from __future__ import annotations

from concurrent.futures import ProcessPoolExecutor
import os
import platform
import statistics
import time

import numpy as np

from .analysis import analyze
from .dsp import RenderConfig, render
from .evolution import CampaignConfig, evaluate_genome
from .genome import active_node_indices, example_genomes
from .storage import environment_info, source_manifest


def _evaluate(task):
    genome, settings = task
    result = evaluate_genome(genome, CampaignConfig.from_dict(settings))
    return result.genome_id, result.render_hash, result.viable


def benchmark(repeats: int = 16) -> dict:
    """Time eight fixed graphs and an ordered two-probe evaluation batch.

    Worker timings include process startup and teardown. They are a reproducible
    short workload, not a promise about campaign scaling or another machine.
    """
    if isinstance(repeats, bool) or not 2 <= repeats <= 256:
        raise ValueError("benchmark repeats must be in [2, 256]")
    fixtures = example_genomes()
    config = RenderConfig(sample_rate=16000, duration=.55, pitch=220., velocity=.8)
    rows = []
    for name, genome in fixtures.items():
        render(genome, config)  # Separate the first invocation from timed repeats.
        render_ms, analysis_ms = [], []
        for _ in range(repeats):
            started = time.perf_counter()
            result = render(genome, config)
            rendered = time.perf_counter()
            analyze(result.samples, config.sample_rate)
            measured = time.perf_counter()
            render_ms.append((rendered - started) * 1000)
            analysis_ms.append((measured - rendered) * 1000)
        median = statistics.median(render_ms)
        rows.append({"fixture": name, "nodes": len(genome["nodes"]),
                     "active_nodes": len(active_node_indices(genome)),
                     "render_median_ms": median,
                     "render_p95_ms": float(np.percentile(render_ms, 95)),
                     "analysis_median_ms": statistics.median(analysis_ms),
                     "audio_seconds_per_render_second": config.duration * 1000 / median})
    search = CampaignConfig(name="qualification-benchmark", evaluations=len(fixtures) * repeats,
                            sample_rate=16000, duration=.55)
    from dataclasses import asdict
    tasks = [(g, asdict(search)) for _ in range(repeats) for g in fixtures.values()]
    batches, reference = [], None
    for workers in (1, 2, 4):
        started = time.perf_counter()
        if workers == 1:
            results = list(map(_evaluate, tasks))
        else:
            with ProcessPoolExecutor(max_workers=workers) as pool:
                results = list(pool.map(_evaluate, tasks, chunksize=1))
        elapsed = time.perf_counter() - started
        if reference is None:
            reference = results
        batches.append({"workers": workers, "evaluations": len(tasks),
                        "probes_per_candidate": len(search.probe_pitches),
                        "elapsed_s": elapsed, "evaluations_per_second": len(tasks) / elapsed,
                        "ordered_hashes_match_serial": results == reference,
                        "viable": sum(row[2] for row in results), "includes_process_startup": True})
    return {"schema": "ecosound.benchmark.v1", "source": source_manifest(),
            "environment": environment_info(), "platform": platform.platform(),
            "logical_cpus_reported": os.cpu_count(), "repeats": repeats,
            "render_config": {"sample_rate": 16000, "duration": .55, "oversample": 1},
            "fixtures": rows, "evaluation_batches": batches,
            "notes": ["Fixed authored fixtures measure throughput; they are not discoveries.",
                      "Complete campaign timings additionally include search, persistence and lineage.",
                      "Concurrent cloud workloads and process startup affect these observations."]}
