from dataclasses import replace
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
import wave

import numpy as np
from numpy.testing import assert_allclose, assert_array_equal

from ecosound.dsp import (RenderConfig, RenderError, _biquad, _envelope, _node,
                          _oscillator, _sparse_comb, render, write_wav)
from ecosound.genome import NODE_SPECS, SCHEMA_VERSION, default_genome, example_genomes, make_node


def graph(nodes, gain=0.35, seed=42):
    return {"schema": SCHEMA_VERSION, "seed": seed, "nodes": nodes,
            "output": len(nodes) - 1, "gain": gain}


class DSPTests(unittest.TestCase):
    def test_sine_frequency_and_pitch_tracking(self):
        for frequency in (110, 440, 1760):
            r = render(graph([make_node("sine")]), RenderConfig(sample_rate=16000, duration=1, pitch=frequency))
            spectrum = np.abs(np.fft.rfft(r.samples * np.hanning(len(r.samples))))
            self.assertEqual(np.argmax(spectrum), frequency)
            self.assertLess(abs(r.diagnostics["output_rms"] - 0.35 * 0.8 / np.sqrt(2)), 0.005)

    def test_same_input_is_exactly_reproducible(self):
        for name, g in example_genomes().items():
            with self.subTest(name=name):
                a, b = render(g), render(json.loads(json.dumps(g)))
                assert_array_equal(a.samples, b.samples)
                self.assertEqual(a.audio_hash, b.audio_hash)

    def test_random_stream_isolated_from_global_numpy_rng(self):
        g = graph([make_node("noise")])
        a = render(g)
        np.random.seed(123)
        np.random.random(5000)
        b = render(g)
        assert_array_equal(a.samples, b.samples)
        self.assertNotEqual(a.audio_hash, render(g, RenderConfig(seed=1)).audio_hash)

    def test_inactive_nodes_do_not_change_samples(self):
        g = default_genome()
        a = render(g)
        g["nodes"].append(make_node("noise"))
        b = render(g)
        assert_array_equal(a.samples, b.samples)
        self.assertEqual(b.diagnostics["active_nodes"], 3)
        self.assertEqual(b.diagnostics["total_nodes"], 4)

    def test_velocity_zero_is_silence(self):
        r = render(default_genome(), RenderConfig(velocity=0))
        assert_array_equal(r.samples, np.zeros_like(r.samples))

    def test_velocity_is_linear_below_limiter(self):
        a = render(default_genome(), RenderConfig(velocity=0.2))
        b = render(default_genome(), RenderConfig(velocity=0.4))
        assert_allclose(b.samples, 2 * a.samples, rtol=0, atol=1e-14)

    def test_envelope_release_uses_level_at_noteoff(self):
        p = make_node("env", params={"attack": 0.2, "release": 0.1})["params"]
        t = np.array([0, 0.05, 0.1, 0.15, 0.2, 0.25])
        y = _envelope(t, 0.1, p)
        assert_allclose(y, [0, 0.25, 0.5, 0.25, 0, 0], atol=1e-12)

    def test_envelope_eventual_silence(self):
        g = default_genome()
        g["nodes"][1] = make_node("env", params={"release": 0.1})
        r = render(g, RenderConfig(duration=1, gate=0.2))
        self.assertLess(np.max(np.abs(r.samples[-2000:])), 1e-12)

    def test_sparse_comb_matches_analytical_impulse_train(self):
        for delay in (1, 7, 137, 1000):
            for gain in (-0.8, 0, 0.9):
                x = np.zeros(1000)
                x[0] = 1
                expected = np.zeros(1000)
                for k, position in enumerate(range(0, 1000, delay)):
                    expected[position] = gain ** k
                assert_allclose(_sparse_comb(x, delay, gain), expected, rtol=1e-13, atol=1e-13)

    def test_long_delay_is_zero_until_time_elapses(self):
        sr, n = 16000, 8000
        x = np.zeros(n)
        x[0] = 1
        p = make_node("delay", [0], {"time": 0.04, "mix": 1})["params"]
        y = _node("delay", p, [x], RenderConfig(sample_rate=sr, duration=0.5), n, sr,
                  np.arange(n) / sr, np.random.default_rng(0))
        self.assertEqual(np.argmax(y), 640)
        self.assertEqual(y[640], 1)
        self.assertEqual(np.count_nonzero(y), 1)

    def test_allpass_has_unit_impulse_energy(self):
        sr, n = 16000, 8000
        x = np.zeros(n)
        x[0] = 1
        p = make_node("allpass", [0], {"time": 0.001, "feedback": 0.8})["params"]
        y = _node("allpass", p, [x], RenderConfig(sample_rate=sr, duration=0.5), n, sr,
                  np.arange(n) / sr, np.random.default_rng(0))
        self.assertAlmostEqual(float(np.sum(y * y)), 1, places=12)

    def test_lowpass_rejects_high_frequency_and_highpass_rejects_low(self):
        sr = 16000
        t = np.arange(sr) / sr
        low = np.sin(2 * np.pi * 100 * t)
        high = np.sin(2 * np.pi * 5000 * t)
        lp_low = _biquad(low, "lowpass", 1000, 0.707, sr)[sr // 4:]
        lp_high = _biquad(high, "lowpass", 1000, 0.707, sr)[sr // 4:]
        hp_low = _biquad(low, "highpass", 1000, 0.707, sr)[sr // 4:]
        hp_high = _biquad(high, "highpass", 1000, 0.707, sr)[sr // 4:]
        self.assertGreater(np.std(lp_low), 0.70)
        self.assertLess(np.std(lp_high), 0.02)
        self.assertLess(np.std(hp_low), 0.01)
        self.assertGreater(np.std(hp_high), 0.70)

    def test_bandpass_center_unity_and_rejection(self):
        sr = 16000
        t = np.arange(sr) / sr
        amplitudes = []
        for frequency in (100, 1000, 6000):
            y = _biquad(np.sin(2 * np.pi * frequency * t), "bandpass", 1000, 4, sr)
            amplitudes.append(float(np.std(y[sr // 4:])))
        self.assertAlmostEqual(amplitudes[1], 1 / np.sqrt(2), places=8)
        self.assertLess(amplitudes[0], 0.03)
        self.assertLess(amplitudes[2], 0.03)

    def test_polyblep_reduces_off_harmonic_alias_energy(self):
        sr = n = 48000
        frequency = 5000
        p = make_node("saw")["params"]
        corrected = _oscillator("saw", p, [], n, sr, frequency)
        naive = 2 * np.remainder(np.arange(n) * frequency / sr, 1) - 1
        mask = np.ones(n // 2 + 1, dtype=bool)
        mask[0] = False
        for harmonic in range(1, int(sr / 2 / frequency) + 1):
            mask[harmonic * frequency] = False
        def energy(x):
            power = np.abs(np.fft.rfft(x)) ** 2
            return power[mask].sum() / power.sum()
        self.assertLess(energy(corrected), energy(naive) * 0.1)

    def test_output_guards_expose_pathology(self):
        nodes = [make_node("sine")]
        for _ in range(8):
            nodes.append(make_node("scale", [len(nodes) - 1], {"gain": 3}))
        r = render(graph(nodes, gain=2))
        self.assertTrue(np.all(np.isfinite(r.samples)))
        self.assertLessEqual(np.max(np.abs(r.samples)), 0.98)
        self.assertGreater(r.diagnostics["raw_peak"], 10)
        self.assertGreater(r.diagnostics["node_guarded_fraction"], 0)
        self.assertGreater(r.diagnostics["limited_fraction"], 0.5)

    def test_dc_input_is_blocked_after_transient(self):
        g = graph([make_node("sine"), make_node("scale", [0], {"gain": 0, "bias": 1})])
        r = render(g, RenderConfig(duration=1))
        self.assertAlmostEqual(r.diagnostics["raw_dc"], 0.28)
        self.assertLess(np.max(np.abs(r.samples[-5000:])), 1e-12)

    def test_all_operations_execute_at_parameter_extremes(self):
        for op, spec in NODE_SPECS.items():
            for bound in ("low", "default", "high"):
                params = {key: getattr(p, bound) for key, p in spec.params.items()}
                inputs = list(range(spec.min_inputs))
                nodes = [make_node("sine"), make_node("noise")]
                nodes.append(make_node(op, inputs, params))
                with self.subTest(op=op, bound=bound):
                    r = render(graph(nodes), RenderConfig(sample_rate=8000, duration=0.08, pitch=70))
                    self.assertEqual(len(r.samples), 640)
                    self.assertTrue(np.all(np.isfinite(r.samples)))
                    self.assertLessEqual(np.max(np.abs(r.samples)), 0.98)

    def test_oversampling_preserves_length_and_reproducibility(self):
        for factor in (1, 2, 4):
            config = RenderConfig(sample_rate=22050, duration=0.123, oversample=factor)
            a, b = render(default_genome(), config), render(default_genome(), config)
            self.assertEqual(len(a.samples), round(22050 * 0.123))
            self.assertEqual(a.audio_hash, b.audio_hash)
            self.assertEqual(a.samples[0], 0)
            self.assertEqual(a.samples[-1], 0)

    def test_configs_and_budgets_are_validated_before_render(self):
        baseline = RenderConfig()
        for name, value in (("sample_rate", 0), ("sample_rate", True), ("duration", float("nan")),
                            ("duration", 31), ("duration", 10**500), ("pitch", -1), ("velocity", 2), ("gate", 10),
                            ("oversample", 8), ("seed", -1)):
            with self.subTest(name=name, value=value), self.assertRaises(RenderError):
                render(default_genome(), replace(baseline, **{name: value}))
        nodes = [make_node("sine")]
        for _ in range(31):
            nodes.append(make_node("scale", [len(nodes) - 1]))
        with self.assertRaisesRegex(RenderError, "budget"):
            render(graph(nodes), RenderConfig(sample_rate=96000, duration=30, oversample=4))

    def test_wav_bytes_and_provenance_repeat_exactly(self):
        r = render(default_genome())
        with tempfile.TemporaryDirectory(prefix="ecosound spaces ") as temp:
            a, b = Path(temp) / "a.wav", Path(temp) / "b.wav"
            self.assertEqual(r.save_wav(a), write_wav(b, r.samples, r.sample_rate))
            self.assertEqual(a.read_bytes(), b.read_bytes())
            with wave.open(str(a), "rb") as f:
                self.assertEqual(f.getnchannels(), 1)
                self.assertEqual(f.getframerate(), r.sample_rate)
                self.assertEqual(f.getnframes(), len(r.samples))
                self.assertEqual(hashlib.sha256(f.readframes(f.getnframes())).hexdigest(), r.pcm16_hash)
        self.assertEqual(r.provenance["audio_sha256"], r.audio_hash)
        self.assertEqual(r.provenance["genome_id"], r.genome_id)

    def test_wav_refuses_nonfinite_data(self):
        with tempfile.TemporaryDirectory() as temp, self.assertRaises(RenderError):
            write_wav(Path(temp) / "bad.wav", np.array([0, np.nan]), 22050)


if __name__ == "__main__":
    unittest.main()
