"""Настройки интерфейса, общие для графика, подписей и нижней панели."""

import json
import math
from pathlib import Path


DEFAULTS = {
    "signal_bandwidths_khz": [6.25, 12.5, 25.0],
    "detection_threshold_db": 3.0,
    "merge_above_noise_db": 0.5,
    "minimum_signal_width_khz": 8.0,
    "spur_mask_enabled": True,          # глушить пики на частотах спуров из калибровки 50 Ом
    "spur_mask_tolerance_khz": 5.0,     # допуск совпадения частоты пика со спуром
    "narrow_spike_removal": True,       # гасить узкие спуры-иголки (birdie тактов/USB, DC/LO)
    "narrow_spike_max_width_khz": 6.0,  # макс. ширина спура (шире — это сигнал, не трогаем)
    "narrow_spike_min_prom_db": 4.0,    # на сколько дБ спур торчит над локальной медианой (иголки ~4-5 дБ)
    # Ручное глушение «плохих» диапазонов (как exclude-range в SDR#): список пар [от_МГц, до_МГц].
    # На отображении линия/слои в этих полосах прижимаются к полу. Для известных внутренних
    # артефактов у края развёртки (напр. 995-1000 МГц), которые каталог спуров ловит плохо.
    "blank_ranges_mhz": [],
    # Подавление IQ-зеркал: образ сигнала f лежит на 2*центр_сегмента - f и слабее оригинала.
    "iq_image_removal": False,            # по умолчанию выкл (на 50 Ом зеркал нет; включать с антенной)
    "iq_image_min_rejection_db": 20.0,    # образ должен быть слабее источника не меньше чем на столько
    "iq_image_source_min_db": 12.0,       # искать зеркала только у пиков выше фона на столько
    "iq_image_tolerance_khz": 5.0,        # допуск совпадения частоты образа
    "peak_min_prominence_db": 1.0,
    "peak_side_offset_khz": 6.25,
    "signatures": [],
    "signature_templates": [],
    "spectrum_height_ratio": 0.20,
    "table_font_size": 8,
    "peak_label_font_size": 8,
    "axis_font_size": 9,
    "control_font_size": 9,
    "font_family": "DejaVu Sans",
    "show_peak_labels": True,
    "show_median": True,
    "show_threshold": False,
    "show_merge": False,
    "show_signal_fill": True,
    "show_signal_table": True,
    "show_persistence": False,       # накопление по проходам (max-hold с раскраской)
    "show_pass_layers": True,        # рисовать каждый проход отдельным цветным слоем
    "persistence_passes": 6,         # сколько последних проходов объединять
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


def parse_blank_ranges(value):
    """Список пар [от_МГц, до_МГц] для глушения. Принимает список пар ИЛИ строку
    "995-1000, 1200-1210". Невалидные пары отбрасываются; результат — отсортированный список
    [lo, hi] с 0 <= lo < hi."""
    pairs = []
    if isinstance(value, str):
        items = []
        for chunk in value.replace(";", ",").split(","):
            chunk = chunk.strip()
            if not chunk:
                continue
            parts = chunk.replace("..", "-").split("-")
            if len(parts) == 2:
                items.append(parts)
    elif isinstance(value, (list, tuple)):
        items = value
    else:
        return []
    for entry in items:
        try:
            if isinstance(entry, (list, tuple)) and len(entry) == 2:
                lo, hi = float(entry[0]), float(entry[1])
            else:
                lo, hi = float(entry[0]), float(entry[1])
        except (TypeError, ValueError, IndexError):
            continue
        if math.isfinite(lo) and math.isfinite(hi) and 0 <= lo < hi:
            pairs.append([lo, hi])
    return sorted(pairs)


def load_settings(path):
    settings = dict(DEFAULTS)
    settings["blank_ranges_mhz"] = list(DEFAULTS["blank_ranges_mhz"])
    settings["signal_bandwidths_khz"] = list(DEFAULTS["signal_bandwidths_khz"])
    settings["signal_band_rules"] = parse_bandwidth_rules(settings["signal_bandwidths_khz"])
    settings["show_parameters"] = dict(DEFAULTS["show_parameters"])
    settings["display_band"] = dict(DEFAULTS["display_band"])
    settings["signatures"] = []
    settings["signature_templates"] = []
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
        elif key in ("show_peak_labels", "show_signal_table", "show_median",
                     "show_threshold", "show_merge", "show_signal_fill", "show_persistence",
                     "show_pass_layers", "spur_mask_enabled", "narrow_spike_removal",
                     "iq_image_removal"):
            if isinstance(value, bool):
                settings[key] = value
        elif key == "spur_mask_tolerance_khz":
            if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1000:
                settings[key] = float(value)
        elif key == "narrow_spike_max_width_khz":
            if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value <= 100:
                settings[key] = float(value)
        elif key == "narrow_spike_min_prom_db":
            if isinstance(value, (int, float)) and not isinstance(value, bool) and 1 <= value <= 60:
                settings[key] = float(value)
        elif key == "blank_ranges_mhz":
            settings[key] = parse_blank_ranges(value)
        elif key == "iq_image_min_rejection_db":
            if isinstance(value, (int, float)) and not isinstance(value, bool) and 6 <= value <= 60:
                settings[key] = float(value)
        elif key == "iq_image_source_min_db":
            if isinstance(value, (int, float)) and not isinstance(value, bool) and 3 <= value <= 60:
                settings[key] = float(value)
        elif key == "iq_image_tolerance_khz":
            if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value <= 100:
                settings[key] = float(value)
        elif key == "persistence_passes":
            if isinstance(value, (int, float)) and not isinstance(value, bool) and 1 <= value <= 50:
                settings[key] = int(value)
        elif key == "font_family":
            if isinstance(value, str) and value.strip():
                settings[key] = value
        elif key == "spectrum_height_ratio":
            if isinstance(value, (int, float)) and not isinstance(value, bool) and 0.15 <= value <= 0.85:
                settings[key] = value
        elif key == "merge_above_noise_db":
            if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 60:
                settings[key] = float(value)
        elif key == "minimum_signal_width_khz":
            if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 100000:
                settings[key] = float(value)
        elif key == "detection_threshold_db":
            if isinstance(value, (int, float)) and not isinstance(value, bool) and 0.1 <= value <= 60:
                settings[key] = float(value)
        elif key == "peak_min_prominence_db":
            if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 60:
                settings[key] = float(value)
        elif key == "peak_side_offset_khz":
            if isinstance(value, (int, float)) and not isinstance(value, bool) and 0.1 <= value <= 10000:
                settings[key] = float(value)
        elif key == "signatures":
            if isinstance(value, list):
                from signatures import normalize_range, sort_ranges
                normalized = [normalize_range(item) for item in value]
                settings[key] = sort_ranges([item for item in normalized if item is not None])
        elif key == "signature_templates":
            if isinstance(value, list):
                from signatures import normalize_signature
                templates = []
                for item in value:
                    signature = normalize_signature(item) if isinstance(item, dict) else None
                    if signature is not None:
                        name = str(item.get("name", "Шаблон")).strip() or "Шаблон"
                        templates.append({"name": name, **signature})
                settings[key] = templates
    return settings
