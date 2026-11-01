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


class DisplayBandTests(unittest.TestCase):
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
