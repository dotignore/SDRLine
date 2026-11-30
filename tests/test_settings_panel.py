import json
import tempfile
import unittest
from pathlib import Path

from settings_panel import (validate, coerce, get_nested, set_nested,
                            reset_values, EDITABLE, RESET_EXCLUDE)
from viewer_config import DEFAULTS, load_settings


class SettingsPanelLogicTests(unittest.TestCase):
    def test_validate_number_range_and_type(self):
        self.assertEqual(validate("float", (0, 10), "3,5"), (True, 3.5))
        self.assertEqual(validate("float", (0, 10), "20"), (False, None))
        self.assertEqual(validate("float", (0, 10), "abc"), (False, None))
        self.assertEqual(validate("int", (5, 32), "9"), (True, 9))
        self.assertEqual(validate("int", (5, 32), "8.5"), (False, None))

    def test_validate_string_rejects_empty(self):
        self.assertEqual(validate("str", None, "   "), (False, None))
        self.assertEqual(validate("str", None, " Arial "), (True, "Arial"))

    def test_coerce_comma_decimal(self):
        self.assertEqual(coerce("float", "0,5"), 0.5)

    def test_nested_get_set(self):
        data = {"display_band": {"from_mhz": 70.0}, "show_parameters": {"snr": True}}
        set_nested(data, "display_band.from_mhz", 88.0)
        set_nested(data, "show_parameters.snr", False)
        self.assertEqual(get_nested(data, "display_band.from_mhz"), 88.0)
        self.assertFalse(get_nested(data, "show_parameters.snr"))

    def test_every_editable_key_exists_in_defaults(self):
        for key, _label, _kind, _options in EDITABLE:
            top = key.split(".")[0]
            self.assertIn(top, DEFAULTS, f"ключ {key} отсутствует в DEFAULTS")

    def test_reset_restores_defaults_but_keeps_excluded(self):
        settings = {**{k: None for k in DEFAULTS}, "signal_bandwidths_khz": [1, 2],
                    "spectrum_height_ratio": 0.5, "detection_threshold_db": 9.9}
        reset_values(settings)
        self.assertEqual(settings["detection_threshold_db"],
                         DEFAULTS["detection_threshold_db"])
        for key in RESET_EXCLUDE & set(settings):
            if key in ("signal_bandwidths_khz", "spectrum_height_ratio"):
                self.assertNotEqual(settings[key], DEFAULTS.get(key))

    def test_changed_values_survive_save_and_reload(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "s.json"
            data = {"detection_threshold_db": 5.0, "minimum_signal_width_khz": 20.0,
                    "display_band": {"enabled": True, "from_mhz": 88.0, "to_mhz": 108.0},
                    "show_parameters": {"frequency": True, "snr": False,
                                        "in_band_percent": True, "signal_width": True}}
            path.write_text(json.dumps(data), encoding="utf-8")
            loaded = load_settings(path)
            self.assertEqual(loaded["detection_threshold_db"], 5.0)
            self.assertEqual(loaded["minimum_signal_width_khz"], 20.0)
            self.assertEqual(loaded["display_band"]["to_mhz"], 108.0)
            self.assertFalse(loaded["show_parameters"]["snr"])


if __name__ == "__main__":
    unittest.main()
