import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np

import view_iq
from viewer_config import load_settings
from sweep_spectrum import SweepSpectrum


class DisplayBandTests(unittest.TestCase):
    def test_wide_signal_is_not_subtracted_from_spectrum(self):
        frequency = np.linspace(500, 550, 5001)
        power = np.full(frequency.size, -115.0)
        power[3000:3800] = -105.0
        original = power.copy()
        sweep = SweepSpectrum(frequency, power, 10_000, (slice(0, len(power)),),
                              Path('test.manifest.jsonl'),
                              {'start_hz': 500_000_000, 'stop_hz': 550_000_000}, ())
        with patch.object(view_iq, 'save_signal_report'), \
             patch.object(view_iq, 'detect_peaks', return_value=[]):
            fig = view_iq.create_figure(None, spectrum=sweep)
        self.addCleanup(plt.close, fig)
        np.testing.assert_array_equal(fig.spectrum_display.power, original)
        np.testing.assert_array_equal(sweep.power_db, original)
        self.assertGreater(np.median(fig.spectrum_display.power[3200:3600]),
                           np.median(fig.spectrum_display.power[500:1000]) + 9)

    def test_configured_limits_reach_plot_and_navigation(self):
        frequency = np.linspace(400, 460, 128)
        power = np.full(128, -100.0)
        for enabled, expected in ((True, (70, 1000)), (False, (400, 460))):
            with self.subTest(enabled=enabled), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "settings.json"
                path.write_text(json.dumps({"display_band": {
                    "enabled": enabled, "from_mhz": 70, "to_mhz": 1000}}))
                with patch.object(view_iq, "VIEWER_SETTINGS_FILE", path), \
                        patch.object(view_iq, "calculate_spectrum", return_value=(frequency, power)), \
                        patch.object(view_iq.noise_methods, "running_median", return_value=power):
                    fig = view_iq.create_figure(None)
                self.addCleanup(plt.close, fig)
                np.testing.assert_allclose(fig.axes[0].get_xlim(), expected)
                np.testing.assert_allclose(fig.spectrum_navigation.full_limits, expected)

    def test_invalid_bounds_fall_back_to_disabled_default(self):
        for bounds in ((1000, 70), (70, 70), (-1, 1000), (True, 1000), (70, "1000")):
            with self.subTest(bounds=bounds), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / "settings.json"
                path.write_text(json.dumps({"display_band": {
                    "enabled": True, "from_mhz": bounds[0], "to_mhz": bounds[1]}}))
                self.assertFalse(load_settings(path)["display_band"]["enabled"])
