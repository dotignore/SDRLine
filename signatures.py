"""Сигнатуры сигналов по частотным диапазонам: модель, встроенные шаблоны, сопоставление.

Диапазон (signature range): именованная полоса частот [from_mhz, to_mhz] с условиями,
которым должен удовлетворять сигнал, чтобы считаться «своим» (помечается зелёным).
Сигнал, попавший в диапазон, но не прошедший условия, помечается серым. Сигнал вне
всех диапазонов считается прошедшим (обычная пометка).

Условия (сигнатура):
- min_peak_db     — пик над полкой шума не ниже, дБ;
- width_min_khz / width_max_khz — ширина сигнала (по уровню min_level_db над полкой) в пределах;
- min_level_db    — уровень над полкой, на котором меряется ширина (и ниже которого сигнал
                    по этой ширине не опускается);
- max_level_db    — пик не выше, дБ; None = без верхнего ограничения (∞).
"""

import math

DEFAULT_RANGE_COLOR = "#f4b559"  # цвет закраски участка на спектре по умолчанию


def valid_color(value):
    """True, если value — строка вида #rrggbb."""
    if not isinstance(value, str):
        return False
    text = value.strip()
    if len(text) != 7 or text[0] != "#":
        return False
    try:
        int(text[1:], 16)
    except ValueError:
        return False
    return True


# Поля сигнатуры: (ключ, подпись, тип, (min,max)|None). Тип "opt_float" допускает пусто/∞.
SIGNATURE_FIELDS = [
    ("min_peak_db", "Пик над полкой ≥, дБ", "float", (0.0, 120.0)),
    ("width_min_khz", "Ширина от, кГц", "float", (0.0, 100000.0)),
    ("width_max_khz", "Ширина до, кГц", "float", (0.0, 100000.0)),
    ("min_level_db", "Уровень по ширине ≥, дБ", "float", (0.0, 120.0)),
    ("max_level_db", "Пик ≤, дБ (пусто = ∞)", "opt_float", (0.0, 120.0)),
]

# Встроенные типовые шаблоны (только сигнатура, без привязки к частоте).
BUILTIN_TEMPLATES = [
    {"name": "Узкополосный", "min_peak_db": 6.0, "width_min_khz": 1.0,
     "width_max_khz": 16.0, "min_level_db": 3.0, "max_level_db": None},
    {"name": "NFM 12,5 кГц", "min_peak_db": 6.0, "width_min_khz": 6.0,
     "width_max_khz": 18.0, "min_level_db": 3.0, "max_level_db": None},
    {"name": "FM-вещание", "min_peak_db": 10.0, "width_min_khz": 120.0,
     "width_max_khz": 230.0, "min_level_db": 6.0, "max_level_db": None},
    {"name": "Широкополосный", "min_peak_db": 6.0, "width_min_khz": 25.0,
     "width_max_khz": 2000.0, "min_level_db": 3.0, "max_level_db": None},
]

SIGNATURE_KEYS = [f[0] for f in SIGNATURE_FIELDS]


def _num(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def normalize_signature(data):
    """Привести сигнатуру к корректному виду; вернуть новый dict или None, если неверно."""
    if not isinstance(data, dict):
        return None
    out = {}
    for key, _label, kind, bounds in SIGNATURE_FIELDS:
        value = data.get(key)
        if kind == "opt_float":
            if value is None:
                out[key] = None
                continue
        if not _num(value) or not (bounds[0] <= value <= bounds[1]):
            return None
        out[key] = float(value)
    if out["width_min_khz"] > out["width_max_khz"]:
        return None
    if out["max_level_db"] is not None and out["max_level_db"] < out["min_peak_db"]:
        return None
    return out


def normalize_range(data):
    """Диапазон = имя + [from_mhz,to_mhz] + сигнатура. Вернуть dict или None."""
    if not isinstance(data, dict):
        return None
    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        name = "Диапазон"
    frm, to = data.get("from_mhz"), data.get("to_mhz")
    if not _num(frm) or not _num(to) or not (0 <= frm < to):
        return None
    signature = normalize_signature(data)
    if signature is None:
        return None
    color = data.get("color")
    color = color.strip() if valid_color(color) else DEFAULT_RANGE_COLOR
    return {"name": name.strip(), "from_mhz": float(frm), "to_mhz": float(to),
            "color": color, **signature}


def default_range():
    """Новый диапазон со значениями по умолчанию."""
    return {"name": "Новый диапазон", "from_mhz": 70.0, "to_mhz": 100.0,
            "color": DEFAULT_RANGE_COLOR,
            "min_peak_db": 6.0, "width_min_khz": 1.0, "width_max_khz": 25.0,
            "min_level_db": 3.0, "max_level_db": None}


def sort_ranges(ranges):
    """Отсортировать диапазоны по начальной частоте (по первому числу)."""
    return sorted(ranges, key=lambda r: r["from_mhz"])


def level_width_khz(index, frequency_mhz, spectrum_db, noise_db, level_db):
    """Ширина сигнала (кГц) по уровню level_db над полкой вокруг отсчёта index."""
    if index < 0 or index >= len(frequency_mhz):
        return 0.0
    if spectrum_db[index] - noise_db[index] < level_db:
        return 0.0
    left = index
    while left > 0 and spectrum_db[left - 1] - noise_db[left - 1] >= level_db:
        left -= 1
    right = index
    while right + 1 < len(frequency_mhz) and spectrum_db[right + 1] - noise_db[right + 1] >= level_db:
        right += 1
    return float((frequency_mhz[right] - frequency_mhz[left]) * 1000.0)


def range_for(frequency_mhz, ranges):
    """Диапазон, покрывающий частоту, или None."""
    for signature in ranges:
        if signature["from_mhz"] <= frequency_mhz <= signature["to_mhz"]:
            return signature
    return None


def matches(peak, frequency_mhz, spectrum_db, noise_db, signature):
    """Проходит ли сигнал условия сигнатуры."""
    snr = peak.snr_db
    if snr < signature["min_peak_db"]:
        return False
    if signature["max_level_db"] is not None and snr > signature["max_level_db"]:
        return False
    width = level_width_khz(peak.index, frequency_mhz, spectrum_db, noise_db,
                            signature["min_level_db"])
    return signature["width_min_khz"] <= width <= signature["width_max_khz"]


def classify_peaks(peaks, frequency_mhz, spectrum_db, noise_db, ranges):
    """Для каждого пика вернуть True (помечать зелёным) / False (серым).

    Пик внутри диапазона — по его сигнатуре; вне всех диапазонов — всегда True.
    Если диапазонов нет, все пики True (прежнее поведение).
    """
    ordered = sort_ranges(ranges)
    result = []
    for peak in peaks:
        signature = range_for(peak.frequency_mhz, ordered)
        if signature is None:
            result.append(True)
        else:
            result.append(matches(peak, frequency_mhz, spectrum_db, noise_db, signature))
    return result
