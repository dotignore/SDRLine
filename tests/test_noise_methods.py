"""Проверки по известному фону: края фильтра, шум и сильные узкие сигналы."""

import unittest
import numpy as np
import noise_methods as methods


class NoiseBackgroundTests(unittest.TestCase):
    method_names = ("Скользящая медиана",)

    def test_steep_filter_edges_and_signal_rejection(self):
        frequency = np.linspace(0, 61.4, 4096)
        background = (-86 + 7 * (frequency / 61.4) ** 2
                      - 14 * np.exp(-frequency / 0.18)
                      - 21 * np.exp(-(61.4 - frequency) / 0.22))
        measured = background + np.random.default_rng(41).normal(0, 0.12, len(frequency))
        for start, stop, height in ((1000, 1004, 18), (2200, 2204, 12), (3100, 3103, 24)):
            measured[start:stop] += height
        edge = (frequency < 1) | (frequency > 60.4)
        step_hz = 61.4e6 / (len(frequency) - 1)
        for name in self.method_names:
            with self.subTest(method=name):
                baseline = methods.estimate(name, measured, step_hz)
                self.assertLess(np.mean(np.abs(baseline[edge] - background[edge])), 0.15)
                self.assertLess(np.mean(np.abs(baseline - background)), 0.1)
                self.assertLess(np.max(np.abs(baseline[990:1020] - background[990:1020])), 0.3)
                self.assertLess(abs(baseline[0] - background[0]), 0.5)
                self.assertLess(abs(baseline[-1] - background[-1]), 0.5)

    def test_constant_background(self):
        for name in self.method_names:
            with self.subTest(method=name):
                result = methods.estimate(name, np.full(512, -90.0), 15000)
                np.testing.assert_allclose(result, -90, atol=0.01)

    def test_linear_background_does_not_flatten_at_boundaries(self):
        background = np.linspace(-100, -75, 1024)
        for name in self.method_names:
            with self.subTest(method=name):
                result = methods.estimate(name, background, 60000)
                np.testing.assert_allclose(result, background, atol=0.02)


if __name__ == "__main__":
    unittest.main()
