"""Настройки интерфейса, общие для графика, подписей и нижней панели."""

import json
import math
from pathlib import Path


DEFAULTS = {
    "signal_bandwidths_khz": [6.25, 12.5, 25.0],
    "spectrum_height_ratio": 0.20,
    "table_font_size": 8,
    "peak_label_font_size": 8,
    "axis_font_size": 9,
    "control_font_size": 9,
    "font_family": "DejaVu Sans",
    "show_peak_labels": True,
    "show_median": True,
    "show_signal_fill": True,
    "show_signal_table": True,
    "display_band": {"enabled": False, "from_mhz": 70.0, "to_mhz": 1000.0},
    "show_parameters": {"frequency": True, "snr": True, "in_band_percent": True,
                        "signal_width": True},
}


def parse_bandwidth_rules(value):
    if not isinstance(value, (list, tuple)) or not value:
        raise ValueError("signal_bandwidths_khz: нужен непустой список полос.")
    rules = []
    for entry in value:
        if isinstance(entry, dict):
            width = entry.get("width_khz")
            minimum = entry.get("min_percent", 80)
            maximum = entry.get("max_percent", 100)
        else:
            width, minimum, maximum = entry, 80, 100
        if any(not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v)
               for v in (width, minimum, maximum)):
            raise ValueError("У каждой полосы нужны числовые width_khz, min_percent и max_percent.")
        if width <= 0 or not 0 <= minimum <= maximum <= 100:
            raise ValueError("width_khz > 0; границы процентов: 0 <= min_percent <= max_percent <= 100.")
        rules.append({"width_khz": float(width), "min_percent": float(minimum), "max_percent": float(maximum)})
    if len({r["width_khz"] for r in rules}) != len(rules):
        raise ValueError("Ширины полос в signal_bandwidths_khz не должны повторяться.")
    return sorted(rules, key=lambda r: r["width_khz"])


def load_settings(path):
    settings = dict(DEFAULTS)
    settings["signal_bandwidths_khz"] = list(DEFAULTS["signal_bandwidths_khz"])
    settings["signal_band_rules"] = parse_bandwidth_rules(settings["signal_bandwidths_khz"])
    settings["show_parameters"] = dict(DEFAULTS["show_parameters"])
    settings["display_band"] = dict(DEFAULTS["display_band"])
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return settings
    if not isinstance(data, dict):
        return settings
    for key, value in data.items():
        if key == "signal_bandwidths_khz":
            settings["signal_band_rules"] = parse_bandwidth_rules(value)
            settings[key] = [r["width_khz"] for r in settings["signal_band_rules"]]
        elif key == "display_band" and isinstance(value, dict):
            band = {**settings[key], **value}
            bounds = (band["from_mhz"], band["to_mhz"])
            if (isinstance(band["enabled"], bool)
                    and all(isinstance(v, (int, float)) and not isinstance(v, bool)
                            and math.isfinite(v) for v in bounds)
                    and 0 <= bounds[0] < bounds[1]):
                settings[key] = {k: band[k] for k in settings[key]}
        elif key == "show_parameters" and isinstance(value, dict):
            for parameter in settings[key]:
                if isinstance(value.get(parameter), bool):
                    settings[key][parameter] = value[parameter]
        elif key.endswith("font_size"):
            if isinstance(value, (int, float)) and not isinstance(value, bool) and 5 <= value <= 32:
                settings[key] = value
        elif key in ("show_peak_labels", "show_signal_table", "show_median", "show_signal_fill"):
            if isinstance(value, bool):
                settings[key] = value
        elif key == "font_family":
            if isinstance(value, str) and value.strip():
                settings[key] = value
        elif key == "spectrum_height_ratio":
            if isinstance(value, (int, float)) and not isinstance(value, bool) and 0.15 <= value <= 0.85:
                settings[key] = value
    return settings
