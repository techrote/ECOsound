import copy
import json
import unittest

from ecosound.genome import (MAX_NODES, NODE_SPECS, GenomeError, active_node_indices,
                             canonical_json, default_genome, example_genomes,
                             genome_id, graph_manifest, make_node, normalize_genome,
                             validate_genome)


class GenomeTests(unittest.TestCase):
    def test_examples_are_valid_and_distinct(self):
        examples = example_genomes()
        self.assertGreaterEqual(len(examples), 8)
        self.assertEqual(len(examples), len({genome_id(g) for g in examples.values()}))
        for g in examples.values():
            validate_genome(g)

    def test_roundtrip_preserves_identity(self):
        g = default_genome()
        self.assertEqual(genome_id(g), genome_id(json.loads(canonical_json(g))))

    def test_default_elision_has_same_semantics_and_identity(self):
        explicit = default_genome()
        elided = copy.deepcopy(explicit)
        for node in elided["nodes"]:
            node["params"] = {}
        self.assertEqual(canonical_json(explicit), canonical_json(elided))

    def test_canonical_order_independent(self):
        g = default_genome()
        reordered = {key: g[key] for key in reversed(list(g))}
        self.assertEqual(genome_id(g), genome_id(reordered))

    def test_normalize_does_not_mutate_input(self):
        g = default_genome()
        original = copy.deepcopy(g)
        n = normalize_genome(g)
        n["nodes"][0]["params"]["ratio"] = 2
        self.assertEqual(g, original)

    def test_future_schema_refused(self):
        g = default_genome()
        g["schema"] = "ecosound.genome.v999"
        with self.assertRaisesRegex(GenomeError, "schema"):
            validate_genome(g)

    def test_cycles_and_forward_references_refused(self):
        for index in (2, 1, -1, True, "0"):
            g = default_genome()
            g["nodes"][2]["inputs"] = [0, index]
            if index == 1:
                g["nodes"][0]["inputs"] = [1]
            with self.subTest(index=index), self.assertRaises(GenomeError):
                validate_genome(g)

    def test_unknown_fields_refused_instead_of_silently_ignored(self):
        for field in ("feedback_topology", 42):
            g = default_genome()
            g[field] = "ignored?"
            with self.assertRaises(GenomeError):
                validate_genome(g)
        g = default_genome()
        g["nodes"][0]["params"]["typo"] = 0.5
        with self.assertRaises(GenomeError):
            validate_genome(g)

    def test_nonfinite_and_out_of_range_parameters_refused(self):
        for value in (float("nan"), float("inf"), -0.1, 17, True, 10**500):
            g = default_genome()
            g["nodes"][0]["params"]["ratio"] = value
            with self.subTest(value=str(value)[:40]), self.assertRaises(GenomeError):
                validate_genome(g)

    def test_node_count_and_arity_bounds(self):
        for nodes in ([], [make_node("sine")] * (MAX_NODES + 1)):
            g = default_genome()
            g["nodes"] = nodes
            with self.assertRaises(GenomeError):
                validate_genome(g)
        g = default_genome()
        g["nodes"][2]["inputs"] = [0]
        with self.assertRaises(GenomeError):
            validate_genome(g)

    def test_discrete_params_must_be_integral(self):
        with self.assertRaises(GenomeError):
            make_node("quantize", [0], {"levels": 2.5})

    def test_inactive_nodes_remain_genotype_but_not_execution(self):
        g = default_genome()
        g["nodes"].append(make_node("chaos"))
        self.assertEqual(active_node_indices(g), [0, 1, 2])
        manifest = graph_manifest(g)
        self.assertEqual(manifest["active_nodes"], 3)
        self.assertFalse(manifest["nodes"][3]["active"])
        self.assertNotEqual(genome_id(g), genome_id(default_genome()))

    def test_registry_has_complete_bounded_specs(self):
        for op, spec in NODE_SPECS.items():
            with self.subTest(op=op):
                self.assertEqual(spec.name, op)
                self.assertGreaterEqual(spec.max_inputs, spec.min_inputs)
                for ps in spec.params.values():
                    self.assertGreaterEqual(ps.default, ps.low)
                    self.assertLessEqual(ps.default, ps.high)
                    if ps.scale == "log":
                        self.assertGreater(ps.low, 0)


if __name__ == "__main__":
    unittest.main()
