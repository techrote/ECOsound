"""Reference-signal tests for measured properties, not implementation mirrors."""

import json
import unittest

import numpy as np

from ecosound.analysis import analyze, compact_visuals


class AnalysisTests(unittest.TestCase):
    def setUp(self):
        self.sr = 16000
        self.t = np.arange(self.sr, dtype=float) / self.sr

    def sine(self, frequency=500, amplitude=0.5):
        return amplitude * np.sin(2 * np.pi * frequency * self.t)

    def test_sine_known_level_frequency_and_periodicity(self):
        # Four seconds keeps the finite note's real start/end transients small
        # relative to its steady state, while retaining the strict 5-Hz bound.
        result = analyze(np.tile(self.sine(), 4), self.sr)
        m = result["metrics"]
        self.assertTrue(result["viable"])
        self.assertAlmostEqual(m["rms"], 0.5 / np.sqrt(2), places=5)
        self.assertAlmostEqual(m["peak"], 0.5, places=5)
        self.assertAlmostEqual(m["spectral_centroid_hz"], 500, delta=5)
        self.assertAlmostEqual(m["zero_crossing_rate"], 2 * 500 / self.sr, delta=0.001)
        self.assertGreater(m["periodicity"], 0.98)
        self.assertLess(m["spectral_flatness"], 0.0001)
        # Centred windows include the finite note's start/end transitions.
        # Its spectral motion should still be far below stochastic noise.
        noise = np.random.default_rng(19).uniform(-0.5, 0.5, self.sr * 4)
        self.assertLess(m["spectral_flux"], analyze(noise, self.sr)["metrics"]["spectral_flux"] / 10)
        self.assertAlmostEqual(m["temporal_centroid"], 0.5, delta=0.002)

    def test_brightness_monotonically_tracks_sine_frequency(self):
        low = analyze(self.sine(200), self.sr)["descriptors"]["brightness"]
        high = analyze(self.sine(2400), self.sr)["descriptors"]["brightness"]
        self.assertGreater(high, low + 0.3)

    def test_noise_is_flatter_less_periodic_and_broader(self):
        rng = np.random.default_rng(17)
        noise = analyze(rng.uniform(-0.5, 0.5, self.sr), self.sr)
        sine = analyze(self.sine(), self.sr)
        self.assertTrue(noise["viable"])
        self.assertGreater(noise["metrics"]["spectral_flatness"], 0.45)
        self.assertLess(noise["metrics"]["periodicity"], 0.2)
        self.assertGreater(noise["metrics"]["spectral_spread_hz"], 1500)
        self.assertGreater(noise["descriptors"]["noise"], sine["descriptors"]["noise"] + 0.5)

    def test_descriptor_spectral_shape_is_level_invariant(self):
        full = analyze(self.sine(), self.sr)["descriptors"]
        quiet = analyze(self.sine(amplitude=0.005), self.sr)["descriptors"]
        for key in full:
            self.assertAlmostEqual(full[key], quiet[key], places=6)

    def test_decaying_note_is_more_impulsive_than_sustain(self):
        sustained = analyze(self.sine(), self.sr)
        decay = analyze(self.sine() * np.exp(-12 * self.t), self.sr)
        self.assertLess(decay["metrics"]["temporal_centroid"], 0.08)
        self.assertGreater(decay["descriptors"]["impulsiveness"], sustained["descriptors"]["impulsiveness"] + 0.7)
        self.assertLess(decay["metrics"]["decay_time_s"], 0.3)

    def test_frequency_motion_exceeds_stationary_tone(self):
        stationary = analyze(self.sine(), self.sr)["descriptors"]["evolution"]
        sweep = 0.5 * np.sin(2 * np.pi * (150 * self.t + 2000 * self.t * self.t))
        moving = analyze(sweep, self.sr)["descriptors"]["evolution"]
        self.assertGreater(moving, stationary + 0.08)

    def test_silence_dc_clipping_and_nonfinite_rejected(self):
        for x, reason in [
            (np.zeros(self.sr), "silent"),
            (np.full(self.sr, 0.5), "no_ac_energy"),
            (np.where(self.sine() >= 0, 1.0, -1.0), "excessive_clipping"),
            (np.full(self.sr, np.nan), "nonfinite_samples"),
            (np.full(self.sr, 1e300), "amplitude_budget_exceeded"),
        ]:
            with self.subTest(reason=reason):
                result = analyze(x, self.sr)
                self.assertFalse(result["viable"])
                self.assertIn(reason, result["reasons"])
                json.dumps(result, allow_nan=False)

    def test_impulse_spectral_identity_survives_render_boundaries(self):
        # An impulse has equal-magnitude frequency bins. Neither the leading
        # Hann zero nor trailing padding may disguise it as a low-frequency tone.
        results = []
        for position in (0, 1, 4000, 7999):
            x = np.zeros(8000)
            x[position] = 0.5
            result = analyze(x, self.sr)
            self.assertTrue(result["viable"])
            self.assertEqual(result["schema_version"], "ecosound.analysis.v2")
            self.assertTrue(result["method"]["center"])
            self.assertAlmostEqual(result["metrics"]["spectral_centroid_hz"], self.sr / 4, delta=30)
            self.assertGreater(result["metrics"]["spectral_flatness"], 0.98)
            results.append(result)
        centroids = [r["metrics"]["spectral_centroid_hz"] for r in results]
        self.assertLess(max(centroids) - min(centroids), 30)

    def test_short_signal_is_well_formed_and_bounded(self):
        for n in (1, 5, 31, 256):
            result = analyze(np.linspace(-0.5, 0.5, n), self.sr)
            json.dumps(result, allow_nan=False)
            self.assertTrue(all(0 <= v <= 1 for v in result["descriptors"].values()))

    def test_invalid_input_configuration(self):
        for x, sr in [(np.zeros((2, 100)), self.sr), (np.zeros(0), self.sr), (np.zeros(100), 0), (np.zeros(100), 16000.5), (np.ones(100, complex), self.sr)]:
            with self.assertRaises(ValueError):
                analyze(x, sr)

    def test_repeat_is_identical_and_input_unchanged(self):
        x = self.sine()
        original = x.copy()
        first = analyze(x, self.sr)
        second = analyze(x, self.sr)
        self.assertEqual(first, second)
        np.testing.assert_array_equal(x, original)

    def test_visual_summary_preserves_peak_and_size(self):
        x = self.sine()
        x[71] = 0.9
        visuals = compact_visuals(x, self.sr, points=128)
        self.assertEqual(len(visuals["waveform"]), 128)
        self.assertEqual(max(v[1] for v in visuals["waveform"]), 0.9)
        self.assertGreater(len(visuals["spectrum"]), 20)
        self.assertLessEqual(len(visuals["spectrogram"]["db"]), 48)
        json.dumps(visuals, allow_nan=False)

    def test_silent_visualization_does_not_invent_spectral_energy(self):
        visuals = compact_visuals(np.zeros(1000), self.sr)
        self.assertTrue(all(db == -90.0 for _, db in visuals["spectrum"]))
        self.assertTrue(all(db == -80.0 for row in visuals["spectrogram"]["db"] for db in row))

    def test_centered_spectrogram_times_begin_at_zero_and_stay_in_render(self):
        visuals = compact_visuals(self.sine(), self.sr)
        times = visuals["spectrogram"]["times_s"]
        self.assertEqual(times[0], 0.0)
        self.assertLess(times[-1], 1.0)
        self.assertTrue(all(b > a for a, b in zip(times[:-1], times[1:])))


if __name__ == "__main__":
    unittest.main()
