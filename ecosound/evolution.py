"""Deterministic quality-diversity search over bounded synthesis graphs."""
from __future__ import annotations
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from copy import deepcopy
from dataclasses import asdict, dataclass, field
import hashlib
import json
import math
import os
from pathlib import Path
import random
import time
from typing import Any, Callable, Iterable, Mapping
import numpy as np
CAMPAIGN_SCHEMA = 'ecosound.campaign.v1'
LINEAGE_SCHEMA = 'ecosound.lineage.v1'
SEARCH_VERSION = 'ecosound-search-1'
DESCRIPTOR_KEYS = ('brightness', 'noise', 'evolution', 'impulsiveness', 'harmonicity')
MODES = ('topology', 'parameter', 'novelty', 'random', 'map_elites')
TARGETS = ('any', 'percussion', 'sustained', 'texture')
MAX_GRAPH_NODES = 32

@dataclass
class CampaignConfig:
    """evaluations is the total budget, including resumed evaluations."""
    name: str = 'campaign'
    seed: int = 1
    evaluations: int = 1000
    mode: str = 'topology'
    target: str = 'any'
    bins: tuple[int, ...] = (12, 12)
    axes: tuple[str, ...] = ('brightness', 'evolution')
    initial_population: int = 32
    batch_size: int = 8
    workers: int = 1
    sample_rate: int = 16000
    duration: float = 0.55
    probe_pitches: tuple[float, ...] = (110.0, 440.0)
    probe_velocities: tuple[float, ...] = (0.8, 0.8)
    gate_ratio: float = 0.62
    checkpoint_every: int = 64
    novelty_k: int = 10
    novelty_history_limit: int = 1024
    crossover_rate: float = 0.12
    random_injection: float = 0.15

    def validate(self) -> None:
        if not isinstance(self.name, str) or not self.name or len(self.name) > 100:
            raise ValueError('Campaign name must contain 1–100 characters')
        for key, lo, hi in (('seed', 0, 2 ** 63 - 1), ('evaluations', 1, 1000000), ('initial_population', 1, 100000), ('batch_size', 1, 128), ('workers', 1, 32), ('sample_rate', 8000, 96000), ('checkpoint_every', 1, 100000), ('novelty_k', 1, 128), ('novelty_history_limit', 8, 10000)):
            v = getattr(self, key)
            if isinstance(v, bool) or not isinstance(v, int) or (not lo <= v <= hi):
                raise ValueError(f'{key} must be an integer in [{lo}, {hi}]')
        if self.mode not in MODES or self.target not in TARGETS:
            raise ValueError(f'mode must be in {MODES}; target must be in {TARGETS}')
        if not 1 <= len(self.axes) <= 4 or len(self.bins) != len(self.axes):
            raise ValueError('One to four axes require equally many bin counts')
        if len(set(self.axes)) != len(self.axes) or any((a not in DESCRIPTOR_KEYS for a in self.axes)):
            raise ValueError(f'Distinct axes must be selected from {DESCRIPTOR_KEYS}')
        if any((isinstance(b, bool) or not isinstance(b, int) or (not 2 <= b <= 100) for b in self.bins)):
            raise ValueError('Each axis requires 2–100 bins')
        if math.prod(self.bins) > 100000:
            raise ValueError('Archive exceeds 100000 cells')
        for key, lo, hi in (('duration', 0.08, 4.0), ('gate_ratio', 0.05, 0.95), ('crossover_rate', 0.0, 1.0), ('random_injection', 0.0, 1.0)):
            v = getattr(self, key)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or (not math.isfinite(v)) or (not lo <= v <= hi):
                raise ValueError(f'{key} must be finite and in [{lo}, {hi}]')
        if not 1 <= len(self.probe_pitches) <= 8 or len(self.probe_pitches) != len(self.probe_velocities):
            raise ValueError('Supply 1–8 pitches and one velocity for each')
        if any((not math.isfinite(float(p)) or not 20 <= p <= 4000 for p in self.probe_pitches)):
            raise ValueError('Probe pitches must be finite and in [20,4000] Hz')
        if any((not math.isfinite(float(v)) or not 0.05 <= v <= 1 for v in self.probe_velocities)):
            raise ValueError('Probe velocities must be finite and in [.05,1]')

    @classmethod
    def from_dict(cls, data):
        d = dict(data)
        for key in ('bins', 'axes', 'probe_pitches', 'probe_velocities'):
            if key in d:
                d[key] = tuple(d[key])
        result = cls(**d)
        result.validate()
        return result

    def identity_dict(self):
        d = asdict(self)
        for key in ('evaluations', 'workers', 'checkpoint_every'):
            d.pop(key)
        return d

    @property
    def campaign_id(self):
        return hashlib.sha256(_json(self.identity_dict()).encode()).hexdigest()[:12]

@dataclass
class Evaluation:
    genome_id: str
    viable: bool
    quality: float = 0.0
    descriptors: dict = field(default_factory=dict)
    metrics: dict = field(default_factory=dict)
    probes: list = field(default_factory=list)
    reasons: list = field(default_factory=list)
    render_hash: str = ''
    quality_components: dict = field(default_factory=dict)

    def to_dict(self):
        return asdict(self)

@dataclass
class CampaignState:
    config: CampaignConfig
    evaluated: int = 0
    archive: dict = field(default_factory=dict)
    counters: dict = field(default_factory=dict)
    rejections: dict = field(default_factory=dict)
    novelty_history: list = field(default_factory=list)
    pending: list = field(default_factory=list)
    rng_state: Any = None
    best_quality: float = 0.0
    elapsed_seconds: float = 0.0
    max_generation: int = 0
    progress: list = field(default_factory=list)
    provenance: dict = field(default_factory=dict)

    @property
    def summary(self):
        rows = list(self.archive.values())
        signatures = {tuple(sorted((n['op'] for n in r['genome']['nodes']))) for r in rows}
        ops = Counter((n['op'] for r in rows for n in r['genome']['nodes']))
        ranges = {k: [min((r['descriptors'][k] for r in rows), default=0.0), max((r['descriptors'][k] for r in rows), default=0.0)] for k in DESCRIPTOR_KEYS}
        return {'schema': CAMPAIGN_SCHEMA, 'search_version': SEARCH_VERSION, 'campaign_id': self.config.campaign_id, 'name': self.config.name, 'config': asdict(self.config), 'evaluated': self.evaluated, 'occupied_cells': len(rows), 'total_cells': math.prod(self.config.bins), 'coverage': len(rows) / math.prod(self.config.bins), 'qd_score': sum((r['quality'] for r in rows)), 'best_quality': self.best_quality, 'max_generation': self.max_generation, 'unique_genomes': len({r['genome_id'] for r in rows}), 'unique_operator_multisets': len(signatures), 'operator_counts': dict(sorted(ops.items())), 'descriptor_ranges': ranges, 'counters': self.counters, 'rejections': self.rejections, 'elapsed_seconds': self.elapsed_seconds, 'evaluations_per_second': self.evaluated / max(self.elapsed_seconds, 1e-09), 'state_signature': state_signature(self)}

def _json(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), allow_nan=False)

def _atomic_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + '.tmp')
    with temporary.open('w', encoding='utf-8', newline='\n') as f:
        json.dump(value, f, sort_keys=True, indent=2, allow_nan=False)
        f.write('\n')
        f.flush()
        os.fsync(f.fileno())
    os.replace(temporary, path)

def _tuple_tree(value):
    return tuple((_tuple_tree(v) for v in value)) if isinstance(value, list) else value

def _genome_api():
    from . import genome as g
    return g

def _sample_parameter(spec, rng, around=None, strength=0.15, replace=False):
    low, high = (float(spec.low), float(spec.high))
    if around is None or replace:
        if around is None and rng.random() < 0.45:
            around = float(spec.default)
        else:
            value = math.exp(rng.uniform(math.log(low), math.log(high))) if spec.scale == 'log' and low > 0 else rng.uniform(low, high)
            return int(round(value)) if spec.integer else value
    if spec.scale == 'log' and low > 0 and (around > 0):
        value = math.exp(math.log(around) + rng.gauss(0, strength) * math.log(high / low))
    else:
        value = around + rng.gauss(0, strength) * (high - low)
    value = min(high, max(low, value))
    if spec.integer:
        value = int(round(value))
        if value == around and high > low:
            value = int(min(high, max(low, value + rng.choice((-1, 1)))))
    elif value == around:
        value = low + (high - low) * rng.random()
    return value

def _random_node(op, references, rng, main_input=None):
    g = _genome_api()
    spec = g.NODE_SPECS[op]
    arity = spec.min_inputs
    if spec.max_inputs > arity and references and (rng.random() < 0.35):
        arity = rng.randint(arity, spec.max_inputs)
    if arity and (not references):
        raise ValueError(f'Cannot construct {op} without inputs')
    inputs = [rng.choice(references) for _ in range(arity)]
    if inputs and main_input is not None:
        inputs[0] = main_input
    return g.make_node(op, inputs, {key: _sample_parameter(p, rng) for key, p in spec.params.items()})

def random_genome(rng, *, max_nodes=18):
    """Construct a random connected graph with variable sources and topology."""
    g = _genome_api()
    max_nodes = max(3, min(MAX_GRAPH_NODES, max_nodes))
    sources = [op for op in ('sine', 'saw', 'pulse', 'triangle', 'noise', 'impulse', 'chaos') if op in g.NODE_SPECS]
    processors = [op for op, spec in g.NODE_SPECS.items() if spec.min_inputs >= 1]
    nodes = [_random_node(rng.choice(sources), [], rng)]
    output = 0
    for _ in range(rng.randint(2, min(10, max_nodes - 1))):
        refs = list(range(len(nodes)))
        if rng.random() < 0.32 and len(nodes) + 2 < max_nodes:
            choices = sources + [x for x in ('lfo', 'hold', 'env', 'decay') if x in g.NODE_SPECS]
            nodes.append(_random_node(rng.choice(choices), refs, rng))
            refs = list(range(len(nodes)))
        if not processors or len(nodes) >= max_nodes - 2:
            break
        nodes.append(_random_node(rng.choice(processors), refs, rng, output))
        output = len(nodes) - 1
    if len(nodes) <= max_nodes - 2 and rng.random() < 0.75:
        nodes.append(_random_node(rng.choice(('env', 'decay')), list(range(len(nodes))), rng))
        nodes.append(g.make_node('mul', [output, len(nodes) - 1]))
        output = len(nodes) - 1
    result = {'schema': 'ecosound.genome.v1', 'seed': rng.randrange(2 ** 63), 'nodes': nodes, 'output': output, 'gain': rng.uniform(0.12, 0.8)}
    g.validate_genome(result)
    return result

def _prune(genome):
    active = set()
    stack = [genome['output']]
    while stack:
        i = stack.pop()
        if i not in active:
            active.add(i)
            stack.extend(genome['nodes'][i]['inputs'])
    mapping = {old: new for new, old in enumerate(sorted(active))}
    result = deepcopy(genome)
    result['nodes'] = []
    for old in sorted(active):
        node = deepcopy(genome['nodes'][old])
        node['inputs'] = [mapping[i] for i in node['inputs']]
        result['nodes'].append(node)
    result['output'] = mapping[genome['output']]
    return result

def mutate(genome, rng, mode='topology', strength=0.15):
    """Return a valid changed genotype and an inspectable mutation record."""
    g = _genome_api()
    g.validate_genome(genome)
    genome = g.normalize_genome(genome)
    if mode not in MODES:
        raise ValueError(f'Unknown mutation mode {mode!r}')
    if not math.isfinite(strength) or not 0 < strength <= 1:
        raise ValueError('Mutation strength must be in (0,1]')
    parent_id = g.genome_id(genome)
    operations = ['parameter'] if mode == 'parameter' else ['parameter'] * 8 + ['rewire'] * 3 + ['add'] * 3 + ['replace'] * 2 + ['delete', 'duplicate', 'output']
    for attempt in range(24):
        child = deepcopy(genome)
        nodes = child['nodes']
        op = rng.choice(operations)
        event = {'kind': op, 'strength': strength}
        if op == 'parameter':
            choices = [(i, key, spec) for i, node in enumerate(nodes) for key, spec in g.NODE_SPECS[node['op']].params.items()]
            if choices and rng.random() < 0.92:
                i, key, spec = rng.choice(choices)
                before = nodes[i]['params'][key]
                after = _sample_parameter(spec, rng, float(before), strength, rng.random() < 0.12)
                nodes[i]['params'][key] = after
                event.update(node=i, parameter=key, before=before, after=after)
            else:
                before = child['gain']
                child['gain'] = min(2.0, max(0.01, before * math.exp(rng.gauss(0, strength * 3))))
                event.update(parameter='gain', before=before, after=child['gain'])
        elif op == 'rewire':
            choices = [i for i, n in enumerate(nodes) if i > 0 and n['inputs']]
            if not choices:
                continue
            i = rng.choice(choices)
            slot = rng.randrange(len(nodes[i]['inputs']))
            before = nodes[i]['inputs'][slot]
            nodes[i]['inputs'][slot] = rng.randrange(i)
            event.update(node=i, port=slot, before=before, after=nodes[i]['inputs'][slot])
        elif op == 'add':
            if len(nodes) >= MAX_GRAPH_NODES:
                continue
            name = rng.choice([name for name, spec in g.NODE_SPECS.items() if spec.min_inputs > 0])
            nodes.append(_random_node(name, list(range(len(nodes))), rng, child['output']))
            child['output'] = len(nodes) - 1
            event.update(node=len(nodes) - 1, op=name)
        elif op == 'replace':
            i = rng.randrange(len(nodes))
            before = nodes[i]['op']
            choices = [name for name, spec in g.NODE_SPECS.items() if name != before and (i > 0 or spec.min_inputs == 0)]
            name = rng.choice(choices)
            main = nodes[i]['inputs'][0] if nodes[i]['inputs'] else None
            nodes[i] = _random_node(name, list(range(i)), rng, main)
            event.update(node=i, before=before, after=name)
        elif op == 'delete':
            choices = [i for i, node in enumerate(nodes) if node['inputs']]
            if not choices:
                continue
            i = rng.choice(choices)
            replacement = rng.choice(nodes[i]['inputs'])
            for node in nodes:
                node['inputs'] = [replacement if ref == i else ref for ref in node['inputs']]
            if child['output'] == i:
                child['output'] = replacement
            child = _prune(child)
            event.update(node=i, bypass=replacement)
        elif op == 'duplicate':
            if len(nodes) > MAX_GRAPH_NODES - 2:
                continue
            i = rng.randrange(len(nodes))
            duplicate = deepcopy(nodes[i])
            specs = g.NODE_SPECS[duplicate['op']].params
            if specs:
                key = rng.choice(list(specs))
                duplicate['params'][key] = _sample_parameter(specs[key], rng, duplicate['params'][key], strength)
            nodes.append(duplicate)
            nodes.append(g.make_node('mix', [child['output'], len(nodes) - 1]))
            child['output'] = len(nodes) - 1
            event.update(source_node=i, duplicate_node=len(nodes) - 2)
        elif op == 'output':
            before = child['output']
            child['output'] = rng.randrange(len(nodes))
            event.update(before=before, after=child['output'])
        try:
            g.validate_genome(child)
            if g.genome_id(child) != parent_id:
                event['attempts'] = attempt + 1
                return (child, event)
        except (ValueError, TypeError, KeyError):
            continue
    child = deepcopy(genome)
    child['gain'] = 0.011 if abs(genome['gain'] - 0.011) > 1e-12 else 0.012
    return (child, {'kind': 'parameter', 'parameter': 'gain', 'before': genome['gain'], 'after': child['gain'], 'fallback': True})

def crossover(a, b, rng):
    """Transplant a complete dependency closure, rebuilding causal indices."""
    g = _genome_api()
    g.validate_genome(a)
    g.validate_genome(b)
    recipient = _prune(g.normalize_genome(a))
    donor = _prune(g.normalize_genome(b))
    recipients = [(i, slot) for i, n in enumerate(recipient['nodes']) for slot in range(len(n['inputs']))]
    if not recipients:
        child, event = mutate(recipient, rng)
        return (child, {'kind': 'crossover_fallback', 'reason': 'recipient_has_no_input', 'mutation': event})
    for _ in range(16):
        target_node, target_port = rng.choice(recipients)
        donor_root = rng.randrange(len(donor['nodes']))
        rebuilt = []
        index_map = {}

        def visit(which, i):
            key = (which, i)
            if key in index_map:
                return index_map[key]
            source = recipient if which == 'recipient' else donor
            node = deepcopy(source['nodes'][i])
            refs = []
            for slot, ref in enumerate(node['inputs']):
                refs.append(visit('donor', donor_root) if which == 'recipient' and i == target_node and (slot == target_port) else visit(which, ref))
            node['inputs'] = refs
            index_map[key] = len(rebuilt)
            rebuilt.append(node)
            return index_map[key]
        output = visit('recipient', recipient['output'])
        if len(rebuilt) > MAX_GRAPH_NODES:
            continue
        child = {'schema': a['schema'], 'seed': recipient['seed'], 'nodes': rebuilt, 'output': output, 'gain': recipient['gain']}
        g.validate_genome(child)
        if g.genome_id(child) == g.genome_id(a):
            continue
        return (child, {'kind': 'subgraph_crossover', 'recipient_node': target_node, 'recipient_port': target_port, 'donor_root': donor_root, 'donor_nodes_used': sum((k[0] == 'donor' for k in index_map)), 'child_nodes': len(rebuilt)})
    child, event = mutate(a, rng)
    return (child, {'kind': 'crossover_fallback', 'reason': 'size_or_identity', 'mutation': event})

def descriptor_vector(descriptors, axes=DESCRIPTOR_KEYS):
    result = np.asarray([descriptors[a] for a in axes], dtype=np.float64)
    if result.ndim != 1 or not np.all(np.isfinite(result)) or np.any(result < 0) or np.any(result > 1):
        raise ValueError('Descriptors must be finite normalized values in [0,1]')
    return result

def novelty_score(vector, reference, k=10):
    """Mean normalized Euclidean distance to k nearest behavioural neighbours."""
    point = np.asarray(list(vector), dtype=np.float64)
    if point.ndim != 1 or point.size == 0 or (not np.all(np.isfinite(point))) or (k < 1):
        raise ValueError('Novelty needs a finite vector and positive k')
    history = np.asarray(list(reference), dtype=np.float64)
    if history.size == 0:
        return 1.0
    if history.ndim != 2 or history.shape[1] != point.size or (not np.all(np.isfinite(history))):
        raise ValueError('Novelty references have wrong dimensions or nonfinite values')
    distances = np.linalg.norm(history - point, axis=1) / math.sqrt(point.size)
    n = min(k, len(distances))
    return float(np.partition(distances, n - 1)[:n].mean())

def archive_cell(descriptors, axes, bins):
    vector = descriptor_vector(descriptors, axes)
    sizes = tuple(bins)
    if len(sizes) != len(vector) or any((b < 1 for b in sizes)):
        raise ValueError('Archive axes and bins do not match')
    return tuple((min(b - 1, int(float(v) * b)) for v, b in zip(vector, sizes)))

def insert_archive(archive, record, axes, bins):
    """Replace only with strictly higher technical quality; ties preserve age."""
    if not record.get('viable', False):
        return (False, 'rejected', None)
    quality = float(record['quality'])
    if not math.isfinite(quality) or not 0 <= quality <= 1:
        raise ValueError('Archive quality must be finite in [0,1]')
    cell = archive_cell(record['descriptors'], axes, bins)
    key = ','.join(map(str, cell))
    previous = archive.get(key)
    if previous is None or quality > previous['quality'] + 1e-12:
        record['cell'] = list(cell)
        archive[key] = deepcopy(record)
        return (True, 'new_cell' if previous is None else 'replacement', previous['id'] if previous else None)
    return (False, 'dominated', previous['id'])

def _quality(metrics, descriptors, node_count, target, guard_ratio=0.0):
    ac = max(1e-12, float(metrics.get('ac_rms', metrics.get('rms', 0.0))))
    components = {'audibility': min(1.0, max(0.0, math.log10(ac / 1e-05) / 3.0)), 'headroom': max(0.0, 1.0 - max(0.0, metrics.get('peak', 1.0) - 0.75) / 0.25), 'low_dc': max(0.0, 1.0 - min(1.0, abs(metrics.get('dc_ratio', 0.0)) * 4)), 'spectral_activity': min(1.0, max(0.0, metrics.get('spectral_spread_hz', 0.0)) / 150.0), 'parsimony': 1.0 - min(1.0, node_count / MAX_GRAPH_NODES), 'guard_cleanliness': 1.0 - min(1.0, max(0.0, guard_ratio) * 5.0)}
    score = sum((components[k] * w for k, w in (('audibility', 0.3), ('headroom', 0.2), ('low_dc', 0.15), ('spectral_activity', 0.15), ('parsimony', 0.05), ('guard_cleanliness', 0.15))))
    if target != 'any':
        ts = {'percussion': descriptors['impulsiveness'], 'sustained': 1.0 - descriptors['impulsiveness'], 'texture': 0.5 * descriptors['evolution'] + 0.5 * descriptors['noise']}[target]
        components['target_match'] = ts
        score = 0.75 * score + 0.25 * ts
    return (min(1.0, max(0.0, score)), components)

def evaluate_genome(genome, config):
    """Measure all declared probes; graph/render/analysis failures are rejections."""
    if not isinstance(config, CampaignConfig):
        config = CampaignConfig.from_dict(config)
    from .dsp import RenderConfig, render
    from .analysis import analyze
    g = _genome_api()
    try:
        gid = g.genome_id(genome)
    except Exception:
        gid = hashlib.sha256(repr(genome).encode()).hexdigest()
    try:
        g.validate_genome(genome)
        active = g.active_node_indices(genome)
        audio_ops = {'sine', 'triangle', 'saw', 'pulse', 'noise', 'impulse', 'chaos', 'fm', 'pm'}
        if not any(genome['nodes'][i]['op'] in audio_ops for i in active):
            return Evaluation(gid, False, reasons=['no_active_audio_source'])
        probes = []
        reasons = []
        guards = []
        for i, (pitch, velocity) in enumerate(zip(config.probe_pitches, config.probe_velocities)):
            rc = RenderConfig(sample_rate=config.sample_rate, duration=config.duration, pitch=pitch, velocity=velocity, gate=config.duration * config.gate_ratio, seed=0, oversample=1)
            result = render(genome, rc)
            analysis = analyze(result.samples, config.sample_rate)
            diagnostics = {k: v for k, v in result.diagnostics.items() if not any((t in k for t in ('seconds', 'elapsed', 'time_ms')))}
            probes.append({'index': i, 'render_config': asdict(rc), 'audio_hash': result.audio_hash, 'analysis': analysis, 'diagnostics': diagnostics, 'provenance': result.provenance})
            if not analysis.get('viable', False):
                reasons.extend((f'probe_{i}:{r}' for r in analysis.get('reasons', ['nonviable'])))
            if not diagnostics.get('finite', True):
                reasons.append(f'probe_{i}:renderer_nonfinite')
            guards.append(float(diagnostics.get('node_guarded_fraction', 0.0)))
        desc = {k: float(np.mean([p['analysis']['descriptors'][k] for p in probes])) for k in DESCRIPTOR_KEYS}
        descriptor_vector(desc)
        keys = set.intersection(*(set(p['analysis']['metrics']) for p in probes))
        metrics = {k: float(np.mean([p['analysis']['metrics'][k] for p in probes])) for k in sorted(keys) if all((isinstance(p['analysis']['metrics'][k], (int, float)) and (not isinstance(p['analysis']['metrics'][k], bool)) for p in probes))}
        if any((not math.isfinite(v) for v in metrics.values())):
            reasons.append('nonfinite_analysis')
            metrics = {k: v if math.isfinite(v) else 0.0 for k, v in metrics.items()}
        quality, components = _quality(metrics, desc, len(g.active_node_indices(genome)), config.target, max(guards, default=0.0))
        if reasons:
            quality = 0.0
        combined = hashlib.sha256(''.join((p['audio_hash'] for p in probes)).encode()).hexdigest()
        return Evaluation(gid, not reasons, quality, desc, metrics, probes, sorted(set(reasons)), combined, components)
    except Exception as exc:
        return Evaluation(gid, False, reasons=[f'{type(exc).__name__}:{str(exc)[:240]}'])

def _worker_evaluate(task):
    genome, config = task
    return evaluate_genome(genome, CampaignConfig.from_dict(config)).to_dict()

def _parent_selection(state):
    """Compute one immutable parent distribution for an entire proposal batch."""
    elites = [state.archive[k] for k in sorted(state.archive)]
    if state.config.mode != 'novelty' or len(elites) < 3:
        return elites, None
    vectors = [descriptor_vector(e['descriptors']).tolist() for e in elites]
    weights = [0.02 + novelty_score(v, vectors[:i] + vectors[i + 1:], state.config.novelty_k)
               for i, v in enumerate(vectors)]
    return elites, weights


def _select_parent(state, rng, selection=None):
    elites, weights = _parent_selection(state) if selection is None else selection
    if weights is None:
        return rng.choice(elites)
    return rng.choices(elites, weights=weights, k=1)[0]

def _propose_batch(state, rng):
    result = []
    c = state.config
    selection = _parent_selection(state)
    for offset in range(c.batch_size):
        index = state.evaluated + offset
        parents = []
        generation = 0
        if index < c.initial_population or not state.archive or c.mode == 'random' or (rng.random() < c.random_injection):
            genome = random_genome(rng)
            event = {'kind': 'random_founder'}
        else:
            parent = _select_parent(state, rng, selection)
            parents = [parent['id']]
            generation = parent['generation'] + 1
            if c.mode != 'parameter' and len(state.archive) > 1 and (rng.random() < c.crossover_rate):
                alternatives = sorted((r for r in state.archive.values() if r['id'] != parent['id']), key=lambda r: r['id'])
                mate = rng.choice(alternatives)
                genome, event = crossover(parent['genome'], mate['genome'], rng)
                parents.append(mate['id'])
                generation = max(generation, mate['generation'] + 1)
            else:
                genome, event = mutate(parent['genome'], rng, c.mode, 0.08 if rng.random() < 0.7 else 0.35)
        result.append({'id': f'{c.campaign_id}-{index:07d}', 'index': index, 'genome': genome, 'parents': parents, 'generation': generation, 'event': event})
    return result

def state_signature(state):
    """Semantic search state excludes wall-clock timing and total budget."""
    value = {'search_version': SEARCH_VERSION, 'identity': state.config.identity_dict(), 'evaluated': state.evaluated, 'archive': state.archive, 'counters': state.counters, 'rejections': state.rejections, 'novelty_history': state.novelty_history, 'pending': state.pending, 'rng_state': state.rng_state, 'best_quality': state.best_quality, 'max_generation': state.max_generation}
    return hashlib.sha256(_json(value).encode()).hexdigest()

def save_checkpoint(state, output_dir):
    from . import ENGINE_VERSION
    output_dir = Path(output_dir)
    payload = {k: getattr(state, k) for k in ('evaluated', 'archive', 'counters', 'rejections', 'novelty_history', 'pending', 'rng_state', 'best_quality', 'elapsed_seconds', 'max_generation', 'progress')}
    payload.update(schema=CAMPAIGN_SCHEMA, search_version=SEARCH_VERSION, engine_version=ENGINE_VERSION, config=asdict(state.config), state_signature=state_signature(state), provenance=state.provenance)
    _atomic_json(output_dir / 'checkpoint.json', payload)
    _atomic_json(output_dir / 'summary.json', {**state.summary, 'provenance': state.provenance})
    _atomic_json(output_dir / 'archive.json', {'schema': 'ecosound.archive.v1', 'campaign_id': state.config.campaign_id, 'axes': list(state.config.axes), 'bins': list(state.config.bins), 'instruments': [state.archive[k] for k in sorted(state.archive)]})

def load_checkpoint(output_dir, config=None):
    from . import ENGINE_VERSION
    from .storage import source_manifest, environment_info
    with (Path(output_dir) / 'checkpoint.json').open(encoding='utf-8') as f:
        data = json.load(f)
    if data.get('schema') != CAMPAIGN_SCHEMA or data.get('search_version') != SEARCH_VERSION or data.get('engine_version') != ENGINE_VERSION:
        raise ValueError('Checkpoint schema/search/renderer version does not match this engine')
    if data.get('provenance', {}).get('source') != source_manifest():
        raise ValueError('Checkpoint source digest differs; resume requires the exact recorded engine source')
    if data['provenance'].get('environment') != environment_info():
        raise ValueError('Checkpoint numerical environment differs; exact resume requires recorded versions/platform')
    saved = CampaignConfig.from_dict(data['config'])
    if config is not None:
        config.validate()
        if _json(config.identity_dict()) != _json(saved.identity_dict()):
            raise ValueError('Resume would change search-defining configuration')
    state = CampaignState(config or saved, **{key: data[key] for key in ('evaluated', 'archive', 'counters', 'rejections', 'novelty_history', 'pending', 'rng_state', 'best_quality', 'elapsed_seconds', 'max_generation', 'progress')})
    state.provenance = data['provenance']
    if data.get('state_signature') != state_signature(state):
        raise ValueError('Checkpoint state signature mismatch; refusing damaged state')
    if state.config.evaluations < state.evaluated:
        raise ValueError('Requested total budget is smaller than completed evaluations')
    return state

def _recover_lineage(path, state):
    """Verify committed ancestry and replay the archive before truncating a tail.

    History is read incrementally. Only parent identity/generation and the current
    elites stay live; recovery never needs another full copy of the JSONL file.
    """
    count = state.evaluated
    if isinstance(count, bool) or not isinstance(count, int) or not 0 <= count <= state.config.evaluations:
        raise ValueError('Checkpoint evaluation count is invalid')
    campaign_id = state.config.campaign_id
    g = _genome_api()
    seen, replayed = {}, {}
    valid_bytes, trailing = 0, False

    def check_identity(row, index, pending=False):
        if not isinstance(row, dict):
            raise ValueError(f'Lineage row {index} is not an object')
        expected_id = f'{campaign_id}-{index:07d}'
        value = row.get('index')
        if isinstance(value, bool) or not isinstance(value, int) or value != index or row.get('id') != expected_id:
            raise ValueError(f'Lineage identity/order mismatch at evaluation {index}')
        if row['id'] in seen:
            raise ValueError(f'Duplicate lineage identity {row["id"]}')
        if not pending and (row.get('schema') != LINEAGE_SCHEMA or row.get('campaign_id') != campaign_id):
            raise ValueError(f'Lineage schema/campaign mismatch at evaluation {index}')
        g.validate_genome(row.get('genome'))
        gid = g.genome_id(row['genome'])
        if not pending and row.get('genome_id') != gid:
            raise ValueError(f'Lineage genome identity mismatch at evaluation {index}')
        parents = row.get('parents')
        if not isinstance(parents, list) or len(parents) > 2 or any(not isinstance(p, str) for p in parents) or len(set(parents)) != len(parents):
            raise ValueError(f'Invalid parent list at evaluation {index}')
        if any(parent not in seen for parent in parents):
            raise ValueError(f'Lineage parent is missing or not earlier at evaluation {index}')
        expected_generation = 1 + max((seen[p]['generation'] for p in parents), default=-1)
        generation = row.get('generation')
        if isinstance(generation, bool) or not isinstance(generation, int) or generation != expected_generation:
            raise ValueError(f'Lineage generation mismatch at evaluation {index}')
        event = row.get('event')
        if not isinstance(event, dict) or not isinstance(event.get('kind'), str):
            raise ValueError(f'Missing mutation event at evaluation {index}')
        if (event['kind'] == 'random_founder') != (not parents):
            raise ValueError(f'Founder/parent event mismatch at evaluation {index}')
        return {'generation': generation, 'genome_id': gid}

    if not path.exists():
        if count:
            raise ValueError('Checkpoint has evaluations but lineage.jsonl is missing')
    else:
        with path.open('rb') as handle:
            for index in range(count):
                raw = handle.readline()
                if not raw:
                    raise ValueError('Lineage is shorter than checkpoint; refusing incomplete ancestry')
                if not raw.endswith(b'\n'):
                    raise ValueError(f'Committed lineage row {index} is missing its newline; refusing to append')
                try:
                    row = json.loads(raw)
                except (ValueError, UnicodeError) as exc:
                    raise ValueError(f'Invalid committed lineage JSON at evaluation {index}') from exc
                metadata = check_identity(row, index)
                if not isinstance(row.get('viable'), bool):
                    raise ValueError(f'Invalid viability flag at evaluation {index}')
                quality = row.get('quality')
                if isinstance(quality, bool) or not isinstance(quality, (int, float)) or not 0 <= quality <= 1:
                    raise ValueError(f'Invalid lineage quality at evaluation {index}')
                if row['viable']:
                    descriptor_vector(row.get('descriptors', {}))
                    stored_cell = row.get('cell')
                    inserted, status, previous = insert_archive(replayed, row, state.config.axes, state.config.bins)
                    if inserted and stored_cell != row['cell']:
                        raise ValueError(f'Lineage archive cell mismatch at evaluation {index}')
                else:
                    if quality != 0.0:
                        raise ValueError(f'Rejected lineage candidate has nonzero quality at evaluation {index}')
                    inserted, status, previous = False, 'rejected', None
                expected_transition = {'inserted': inserted, 'status': status, 'previous_id': previous}
                if row.get('archive_transition') != expected_transition:
                    raise ValueError(f'Lineage archive transition mismatch at evaluation {index}')
                seen[row['id']] = metadata
            valid_bytes = handle.tell()
            trailing = bool(handle.read(1))
    if _json(replayed) != _json(state.archive):
        raise ValueError('Checkpoint archive differs from replayed committed lineage')
    if not isinstance(state.pending, list) or len(state.pending) > state.config.batch_size:
        raise ValueError('Checkpoint pending batch exceeds its configured budget')
    if state.pending and (count + len(state.pending)) % state.config.batch_size:
        raise ValueError('Checkpoint pending batch is not a complete proposal suffix')
    for offset, proposal in enumerate(state.pending):
        check_identity(proposal, count + offset, pending=True)
    if trailing:
        # The committed prefix was verified in full; only its newer suffix goes.
        with path.open('r+b') as handle:
            handle.truncate(valid_bytes)
            handle.flush()
            os.fsync(handle.fileno())

def run_campaign(config, output_dir, resume=False, evaluator=None, progress_callback=None, should_stop=None):
    """Run bounded evolution; ordered batches make worker count irrelevant.

    Partly consumed proposal batches survive checkpoints, permitting exact resume
    after an arbitrary evaluation. Callback accepts CampaignState each batch;
    should_stop() requests a clean checkpointed stop before the next batch.
    """
    from .storage import source_manifest, environment_info
    if not isinstance(config, CampaignConfig):
        config = CampaignConfig.from_dict(config)
    config.validate()
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    if resume:
        state = load_checkpoint(output_dir, config)
        _recover_lineage(output_dir / 'lineage.jsonl', state)
    else:
        if (output_dir / 'checkpoint.json').exists() or (output_dir / 'lineage.jsonl').exists():
            raise FileExistsError('Campaign output exists; choose a new directory or resume')
        state = CampaignState(config)
        state.provenance = {'source': source_manifest(), 'environment': environment_info()}
    rng = random.Random(config.seed)
    if state.rng_state is not None:
        rng.setstate(_tuple_tree(state.rng_state))
    state.rng_state = rng.getstate()
    _atomic_json(output_dir / 'config.json', asdict(config))
    save_checkpoint(state, output_dir)
    start = time.perf_counter()
    previous_elapsed = state.elapsed_seconds
    clean_completion = False
    executor = ProcessPoolExecutor(max_workers=config.workers) if config.workers > 1 and evaluator is None else None
    try:
        with (output_dir / 'lineage.jsonl').open('a', encoding='utf-8', newline='\n') as lineage:
            while state.evaluated < config.evaluations:
                if should_stop and should_stop():
                    break
                if not state.pending:
                    state.pending = _propose_batch(state, rng)
                    state.rng_state = rng.getstate()
                count = min(len(state.pending), config.evaluations - state.evaluated)
                proposals = state.pending[:count]
                if executor is not None:
                    evaluations = list(executor.map(_worker_evaluate, [(p['genome'], asdict(config)) for p in proposals]))
                else:
                    evaluations = []
                    for proposal in proposals:
                        try:
                            value = (evaluator or evaluate_genome)(proposal['genome'], config)
                            evaluations.append(value.to_dict() if isinstance(value, Evaluation) else dict(value))
                        except Exception as exc:
                            evaluations.append(Evaluation(_genome_api().genome_id(proposal['genome']), False, reasons=[f'{type(exc).__name__}:{str(exc)[:240]}']).to_dict())
                for proposal, evaluation in zip(proposals, evaluations):
                    record = {'schema': LINEAGE_SCHEMA, 'campaign_id': config.campaign_id, **proposal, **evaluation}
                    if record['viable']:
                        try:
                            vector = descriptor_vector(record['descriptors']).tolist()
                            record['novelty'] = novelty_score(vector, state.novelty_history, config.novelty_k)
                            inserted, status, replaced = insert_archive(state.archive, record, config.axes, config.bins)
                            state.novelty_history.append(vector)
                            if len(state.novelty_history) > config.novelty_history_limit:
                                state.novelty_history.pop(0)
                            state.best_quality = max(state.best_quality, record['quality'])
                            state.counters['viable'] = state.counters.get('viable', 0) + 1
                        except (ValueError, KeyError, TypeError) as exc:
                            record.update(viable=False, quality=0.0, reasons=[f'invalid_evaluation:{exc}'])
                    if not record['viable']:
                        inserted, status, replaced = (False, 'rejected', None)
                        record['novelty'] = 0.0
                        for reason in record.get('reasons', ['unspecified']):
                            state.rejections[reason] = state.rejections.get(reason, 0) + 1
                    record['archive_transition'] = {'inserted': inserted, 'status': status, 'previous_id': replaced}
                    if inserted:
                        state.archive[','.join(map(str, record['cell']))] = deepcopy(record)
                    state.counters[status] = state.counters.get(status, 0) + 1
                    kind = record['event']['kind']
                    state.counters[kind] = state.counters.get(kind, 0) + 1
                    state.max_generation = max(state.max_generation, record['generation'])
                    lineage.write(_json(record) + '\n')
                    state.evaluated += 1
                    state.pending.pop(0)
                    if state.evaluated % config.checkpoint_every == 0:
                        lineage.flush()
                        os.fsync(lineage.fileno())
                        state.elapsed_seconds = previous_elapsed + time.perf_counter() - start
                        state.progress.append({'evaluated': state.evaluated, 'occupied_cells': len(state.archive), 'best_quality': state.best_quality, 'viable': state.counters.get('viable', 0)})
                        save_checkpoint(state, output_dir)
                state.elapsed_seconds = previous_elapsed + time.perf_counter() - start
                if progress_callback:
                    progress_callback(state)
            lineage.flush()
            os.fsync(lineage.fileno())
        clean_completion = True
    finally:
        if executor is not None:
            executor.shutdown(wait=True, cancel_futures=True)
        state.elapsed_seconds = previous_elapsed + time.perf_counter() - start
        if clean_completion:
            save_checkpoint(state, output_dir)
    return state

def inspect_lineage(output_dir, candidate_id):
    """Return all ancestors in evaluation order, rejecting broken parent links."""
    records = {}
    with (Path(output_dir) / 'lineage.jsonl').open(encoding='utf-8') as f:
        for line in f:
            record = json.loads(line)
            records[record['id']] = record
    if candidate_id not in records:
        raise KeyError(f'Candidate {candidate_id!r} is absent')
    wanted = set()
    stack = [candidate_id]
    while stack:
        cid = stack.pop()
        if cid in wanted:
            continue
        if cid not in records:
            raise ValueError(f'Broken lineage: missing parent {cid}')
        wanted.add(cid)
        stack.extend(records[cid]['parents'])
    return sorted((records[cid] for cid in wanted), key=lambda r: r['index'])
