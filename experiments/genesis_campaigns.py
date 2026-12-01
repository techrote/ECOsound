"""Reproduce the six-regime GENESIS population on one exact scientific source."""
from __future__ import annotations
import argparse
from pathlib import Path
import shutil
import time
from ecosound.evolution import CampaignConfig, run_campaign
from ecosound.storage import compress_record, environment_info, read_json, source_manifest, write_json


def configurations(workers=4, scale=1.0):
    def make(name, seed, evaluations, **kwargs):
        return CampaignConfig(name=name, seed=seed, evaluations=max(64, round(evaluations * scale)), workers=workers, **kwargs)
    return [
        make('topology-atlas', 1012026, 4096, bins=(16, 16)),
        make('novelty-frontier', 2022026, 4096, mode='novelty', bins=(16, 16)),
        make('percussion-garden', 3032026, 2048, target='percussion', axes=('brightness', 'impulsiveness'), bins=(14, 14), duration=.7),
        make('sustained-lattice', 4042026, 2048, target='sustained', axes=('brightness', 'noise'), bins=(14, 14), duration=1.2, gate_ratio=.85),
        make('texture-canopy', 5052026, 2048, mode='novelty', target='texture', axes=('noise', 'evolution'), bins=(16, 16), duration=.95),
        make('multiprobe-ecology', 6062026, 2048, axes=('brightness', 'harmonicity'), bins=(16, 16), duration=.7,
             probe_pitches=(55., 110., 220., 440., 880.), probe_velocities=(.4, .65, .8, .9, 1.)),
    ]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=Path('campaigns/genesis'))
    parser.add_argument('--workers', type=int, default=4)
    parser.add_argument('--scale', type=float, default=1.0)
    args = parser.parse_args()
    source = source_manifest()
    snapshot = args.output / 'source_snapshot'
    snapshot.mkdir(parents=True, exist_ok=True)
    for name in source['files']:
        destination = snapshot / name
        if not destination.exists():
            shutil.copy2(Path(__file__).resolve().parents[1] / 'ecosound' / name, destination)
    write_json(snapshot / 'manifest.json', source)
    summaries, started = [], time.perf_counter()
    for config in configurations(args.workers, args.scale):
        if source_manifest() != source:
            raise RuntimeError('Scientific source changed during suite; refusing mixed-source evidence')
        destination = args.output / config.name
        print(f'Starting {config.name}: {config.evaluations} candidates', flush=True)
        previous = read_json(destination / 'summary.json') if (destination / 'summary.json').exists() else None
        if previous and previous['evaluated'] == config.evaluations:
            if previous.get('provenance', {}).get('source') != source:
                raise RuntimeError('Completed campaign belongs to another scientific source')
            summary = previous
        else:
            state = run_campaign(config, destination, resume=(destination / 'checkpoint.json').exists())
            summary = {**state.summary, 'provenance': state.provenance}
        summaries.append(summary)
        print(f"Completed {config.name}: {summary['occupied_cells']} cells; {summary['evaluations_per_second']:.1f} evaluations/s", flush=True)
        write_json(args.output / 'suite.json', {'schema': 'ecosound.campaign-suite.v1', 'source': source,
                   'environment': environment_info(), 'summaries': summaries,
                   'evaluated': sum(s['evaluated'] for s in summaries), 'elapsed_s': time.perf_counter() - started})
        for name in ('lineage.jsonl', 'checkpoint.json', 'archive.json'):
            if (destination / name).exists():
                compress_record(destination / name)
    if source_manifest() != source:
        raise RuntimeError('Scientific source changed before suite finalization')


if __name__ == '__main__':
    main()
