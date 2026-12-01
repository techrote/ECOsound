"""Evolution contracts, not a mirror of implementation details."""
from copy import deepcopy
from dataclasses import replace
import json
from pathlib import Path
import random
import tempfile
import unittest
import numpy as np
from ecosound.genome import validate_genome, genome_id, default_genome, example_genomes, make_node
from ecosound.evolution import CampaignConfig, Evaluation, DESCRIPTOR_KEYS, random_genome, mutate, crossover, novelty_score, archive_cell, insert_archive, run_campaign, load_checkpoint, state_signature, inspect_lineage, evaluate_genome

def synthetic_evaluator(genome, config):
    """Deterministic cheap test landscape with unrelated axes and quality."""
    gid = genome_id(genome)
    values = [int(gid[i:i + 8], 16) / (2 ** 32 - 1) for i in range(0, 48, 8)]
    return Evaluation(gid, True, values[5], dict(zip(DESCRIPTOR_KEYS, values[:5])), render_hash=gid)

class GraphEvolutionTests(unittest.TestCase):

    def test_random_architectures_have_valid_variable_structure(self):
        rng = random.Random(913)
        structures = set()
        ids = set()
        for _ in range(150):
            genome = random_genome(rng)
            validate_genome(genome)
            ids.add(genome_id(genome))
            structures.add(tuple(((n['op'], tuple(n['inputs'])) for n in genome['nodes'])))
        self.assertEqual(len(ids), 150)
        self.assertGreater(len(structures), 140)

    def test_mutation_preserves_dag_and_changes_parent(self):
        rng = random.Random(44)
        parent = random_genome(rng)
        events = set()
        for _ in range(500):
            before = deepcopy(parent)
            child, event = mutate(parent, rng)
            validate_genome(child)
            self.assertNotEqual(genome_id(parent), genome_id(child))
            self.assertEqual(parent, before)
            events.add(event['kind'])
            parent = child
        self.assertGreaterEqual(len(events), 6)

    def test_parameter_mutation_does_not_change_topology(self):
        rng = random.Random(5)
        parent = random_genome(rng)
        for _ in range(40):
            child, event = mutate(parent, rng, 'parameter')
            self.assertEqual([(n['op'], n['inputs']) for n in parent['nodes']], [(n['op'], n['inputs']) for n in child['nodes']])
            self.assertEqual(parent['output'], child['output'])
            self.assertEqual(event['kind'], 'parameter')

    def test_crossover_rebuilds_bounded_causal_graphs(self):
        rng = random.Random(634)
        successful = 0
        for _ in range(150):
            a = random_genome(rng)
            b = random_genome(rng)
            before = deepcopy(a)
            child, event = crossover(a, b, rng)
            validate_genome(child)
            self.assertLessEqual(len(child['nodes']), 32)
            self.assertEqual(a, before)
            self.assertNotEqual(genome_id(child), genome_id(a))
            successful += event['kind'] == 'subgraph_crossover'
        self.assertGreater(successful, 100)

    def test_zero_sized_novelty_history_and_known_distances(self):
        self.assertEqual(novelty_score([0, 0], []), 1.0)
        self.assertEqual(novelty_score([0, 0], [[1, 1]], 1), 1.0)
        self.assertEqual(novelty_score([0, 0], [[0, 0], [1, 1]], 1), 0.0)
        self.assertAlmostEqual(novelty_score([0, 0], [[0, 0], [1, 1]], 2), 0.5)
        with self.assertRaises(ValueError):
            novelty_score([0, 0], [[float('nan'), 0]])

    def test_archive_edges_ties_and_invalid_quality(self):
        desc = dict.fromkeys(DESCRIPTOR_KEYS, 1.0)
        self.assertEqual(archive_cell(desc, ('brightness', 'noise'), (10, 12)), (9, 11))
        archive = {}
        first = {'id': 'a', 'quality': 0.4, 'viable': True, 'descriptors': desc}
        self.assertTrue(insert_archive(archive, first, ('brightness', 'noise'), (10, 12))[0])
        self.assertFalse(insert_archive(archive, {**first, 'id': 'b'}, ('brightness', 'noise'), (10, 12))[0])
        self.assertTrue(insert_archive(archive, {**first, 'id': 'c', 'quality': 0.8}, ('brightness', 'noise'), (10, 12))[0])
        with self.assertRaises(ValueError):
            insert_archive(archive, {**first, 'quality': float('nan')}, ('brightness', 'noise'), (10, 12))

class CampaignTests(unittest.TestCase):

    def config(self, **kwargs):
        return replace(CampaignConfig(name='qualification', seed=91, evaluations=69, initial_population=8, batch_size=8, checkpoint_every=13), **kwargs)

    def test_resume_inside_batch_matches_uninterrupted(self):
        with tempfile.TemporaryDirectory() as td:
            a = Path(td) / 'a'
            b = Path(td) / 'b'
            whole = run_campaign(self.config(), a, evaluator=synthetic_evaluator)
            partial = run_campaign(self.config(evaluations=19), b, evaluator=synthetic_evaluator)
            self.assertEqual(len(partial.pending), 5)
            resumed = run_campaign(self.config(), b, resume=True, evaluator=synthetic_evaluator)
            self.assertEqual(state_signature(whole), state_signature(resumed))
            self.assertEqual((a / 'lineage.jsonl').read_text(), (b / 'lineage.jsonl').read_text())
            self.assertEqual(resumed.evaluated, 69)

    def test_failed_candidate_does_not_stop_campaign(self):
        calls = 0

        def flaky(genome, config):
            nonlocal calls
            calls += 1
            if calls % 3 == 0:
                raise ArithmeticError('deliberate test fault')
            return synthetic_evaluator(genome, config)
        with tempfile.TemporaryDirectory() as td:
            state = run_campaign(self.config(evaluations=24), td, evaluator=flaky)
            self.assertEqual(state.evaluated, 24)
            self.assertEqual(state.counters['rejected'], 8)
            self.assertGreater(len(state.archive), 0)

    def test_lineage_closure_and_parent_order(self):
        with tempfile.TemporaryDirectory() as td:
            state = run_campaign(self.config(evaluations=80, random_injection=0.0, crossover_rate=0.6), td, evaluator=synthetic_evaluator)
            selected = max(state.archive.values(), key=lambda r: r['generation'])
            lineage = inspect_lineage(td, selected['id'])
            indices = {r['id']: r['index'] for r in lineage}
            self.assertGreater(selected['generation'], 0)
            for r in lineage:
                for parent in r['parents']:
                    self.assertLess(indices[parent], r['index'])
            self.assertTrue(all(('genome' in r for r in lineage)))

    def test_resume_rejects_changed_search_or_damaged_state(self):
        with tempfile.TemporaryDirectory() as td:
            run_campaign(self.config(evaluations=8), td, evaluator=synthetic_evaluator)
            with self.assertRaisesRegex(ValueError, 'search-defining'):
                load_checkpoint(td, self.config(seed=92))
            path = Path(td) / 'checkpoint.json'
            data = json.loads(path.read_text())
            data['evaluated'] = 7
            path.write_text(json.dumps(data))
            with self.assertRaisesRegex(ValueError, 'signature'):
                load_checkpoint(td)

    def test_resume_recovers_uncommitted_trailing_lineage(self):
        with tempfile.TemporaryDirectory() as td:
            run_campaign(self.config(evaluations=19), td, evaluator=synthetic_evaluator)
            with (Path(td) / 'lineage.jsonl').open('a') as f:
                f.write('{broken partial append\n')
            state = run_campaign(self.config(evaluations=20), td, resume=True, evaluator=synthetic_evaluator)
            self.assertEqual(state.evaluated, 20)
            self.assertEqual(len((Path(td) / 'lineage.jsonl').read_text().splitlines()), 20)

    def test_clean_stop_keeps_resumable_state(self):
        last = []
        with tempfile.TemporaryDirectory() as td:
            state = run_campaign(self.config(), td, evaluator=synthetic_evaluator, progress_callback=lambda s: last.append(s.evaluated), should_stop=lambda: len(last) >= 2)
            self.assertEqual(state.evaluated, 16)
            self.assertEqual(load_checkpoint(td).evaluated, 16)

    def test_real_dsp_parallel_order_is_deterministic(self):
        config = self.config(evaluations=24, sample_rate=8000, duration=0.12, initial_population=8)
        with tempfile.TemporaryDirectory() as td:
            one = run_campaign(config, Path(td) / 'one')
            two = run_campaign(replace(config, workers=2), Path(td) / 'two')
            self.assertEqual(state_signature(one), state_signature(two))
            self.assertGreater(one.counters.get('viable', 0), 0)

    def test_real_genome_full_roundtrip(self):
        g = default_genome(20)
        c = self.config(evaluations=8)
        first = evaluate_genome(g, c)
        second = evaluate_genome(json.loads(json.dumps(g)), c)
        self.assertTrue(first.viable, first.reasons)
        self.assertEqual(first.to_dict(), second.to_dict())
        self.assertEqual(len(first.probes), 2)

    def test_conditioning_transient_without_audio_source_is_rejected(self):
        genome = {'schema': 'ecosound.genome.v1', 'seed': 1,
                  'nodes': [make_node('env')], 'output': 0, 'gain': .35}
        rejected = evaluate_genome(genome, self.config())
        self.assertFalse(rejected.viable)
        self.assertEqual(rejected.reasons, ['no_active_audio_source'])
        # A disconnected oscillator must not qualify an envelope-only output.
        genome['nodes'].append(make_node('sine'))
        self.assertFalse(evaluate_genome(genome, self.config()).viable)
        genome['nodes'].append(make_node('mul', [1, 0]))
        genome['output'] = 2
        self.assertTrue(evaluate_genome(genome, self.config()).viable)

    def test_invalid_config_budgets(self):
        for config in (self.config(evaluations=0), self.config(workers=0), self.config(duration=float('inf')), self.config(axes=('brightness', 'brightness')), self.config(bins=(0, 12))):
            with self.assertRaises(ValueError):
                config.validate()
if __name__ == '__main__':
    unittest.main()
