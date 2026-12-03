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

# Дополнительная маска по ITU-R SM.328 (ширина относительно ПИКА). Все поля опциональны:
# пусто = проверка выключена. x-дБ ширина: ширина на уровне x дБ ниже пика.
# Занимаемая β%: полоса, вне которой суммарно (100−β)% мощности (по β/2 с каждой стороны).
SM328_FIELDS = [
    ("xdb_level_db", "Уровень x ниже пика, дБ", "opt_float", (0.0, 120.0)),
    ("xdb_min_khz", "Ширина −x дБ от, кГц", "opt_float", (0.0, 100000.0)),
    ("xdb_max_khz", "Ширина −x дБ до, кГц", "opt_float", (0.0, 100000.0)),
    ("occupied_beta_percent", "Занимаемая β, %", "opt_float", (0.0, 50.0)),
    ("occupied_min_khz", "Занимаемая от, кГц", "opt_float", (0.0, 100000.0)),
    ("occupied_max_khz", "Занимаемая до, кГц", "opt_float", (0.0, 100000.0)),
]

# Встроенные типовые шаблоны (только сигнатура, без привязки к частоте).
BUILTIN_TEMPLATES = [
    {"name": "Узкополосный", "min_peak_db": 6.0, "width_min_khz": 1.0,
     "width_max_khz": 16.0, "min_level_db": 3.0, "max_level_db": None},
    {"name": "NFM 12,5 кГц", "min_peak_db": 6.0, "width_min_khz": 6.0,
     "width_max_khz": 18.0, "min_level_db": 3.0, "max_level_db": None},
    # FM-вещание: детекция по SM.328. Ширина меряется по измеримому уровню −10 дБ от пика
    # (−26 дБ уходит ниже полки при SNR<26 и «разбегается»). Границы заданы широко —
    # отсекаются узкие спуры и слишком широкие всплески; пользователь подстраивает под эфир.
    {"name": "FM-вещание", "min_peak_db": 12.0, "width_min_khz": 60.0,
     "width_max_khz": 600.0, "min_level_db": 3.0, "max_level_db": None,
     "xdb_level_db": 10.0, "xdb_min_khz": 60.0, "xdb_max_khz": 400.0,
     "occupied_beta_percent": 1.0, "occupied_min_khz": 60.0, "occupied_max_khz": 400.0},
    {"name": "Широкополосный", "min_peak_db": 6.0, "width_min_khz": 25.0,
     "width_max_khz": 2000.0, "min_level_db": 3.0, "max_level_db": None},
]

SIGNATURE_KEYS = [f[0] for f in SIGNATURE_FIELDS]


def _num(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def normalize_signature(data):
    """Привести сигнатуру к корректному виду; вернуть новый dict или None, если неверно.

    Все поля опциональны: пусто (None) = критерий выключен. Сигнатура — набор включённых
    критериев, которые проверяются по «И» (см. matches). Пустая сигнатура пропускает всё.
    """
    if not isinstance(data, dict):
        return None
    out = {}
    for key, _label, _kind, bounds in SIGNATURE_FIELDS + SM328_FIELDS:
        value = data.get(key)
        if value is None:
            out[key] = None
            continue
        if not _num(value) or not (bounds[0] <= value <= bounds[1]):
            return None
        out[key] = float(value)
    # Согласованность диапазонов — только если обе границы заданы.
    for lo, hi in (("width_min_khz", "width_max_khz"), ("xdb_min_khz", "xdb_max_khz"),
                   ("occupied_min_khz", "occupied_max_khz")):
        if out[lo] is not None and out[hi] is not None and out[lo] > out[hi]:
            return None
    if (out["max_level_db"] is not None and out["min_peak_db"] is not None
            and out["max_level_db"] < out["min_peak_db"]):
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
    raw_filters = data.get("filters")
    filters = ([f.strip() for f in raw_filters if isinstance(f, str) and f.strip()]
               if isinstance(raw_filters, list) else [])
    return {"name": name.strip(), "from_mhz": float(frm), "to_mhz": float(to),
            "color": color, "filters": filters, **signature}


def default_range():
    """Новый диапазон со значениями по умолчанию."""
    return {"name": "Новый диапазон", "from_mhz": 70.0, "to_mhz": 100.0,
            "color": DEFAULT_RANGE_COLOR, "filters": [],
            "min_peak_db": 6.0, "width_min_khz": 1.0, "width_max_khz": 25.0,
            "min_level_db": 3.0, "max_level_db": None}


def template_map(custom_templates):
    """Карта {имя: сигнатура} из встроенных и своих шаблонов (свой перекрывает встроенный)."""
    mapping = {}
    for template in BUILTIN_TEMPLATES:
        mapping[template["name"]] = template
    for template in (custom_templates or []):
        if isinstance(template, dict) and isinstance(template.get("name"), str):
            mapping[template["name"]] = template
    return mapping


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


def xdb_bandwidth_khz(index, frequency_mhz, spectrum_db, x_db):
    """Ширина сигнала (кГц) на уровне x_db ниже пика (B_x по SM.328) вокруг index."""
    n = len(frequency_mhz)
    if index < 0 or index >= n:
        return 0.0
    level = spectrum_db[index] - x_db
    left = index
    while left > 0 and spectrum_db[left - 1] >= level:
        left -= 1
    right = index
    while right + 1 < n and spectrum_db[right + 1] >= level:
        right += 1
    return float((frequency_mhz[right] - frequency_mhz[left]) * 1000.0)


def occupied_bandwidth_khz(index, frequency_mhz, spectrum_db, noise_db, beta_percent):
    """Занимаемая полоса (кГц) по SM.328: вне неё суммарно β% мощности (β/2 с каждой стороны).

    Мощность — линейная, сверх полки шума, на непрерывном участке над полкой вокруг index.
    """
    import numpy as np
    n = len(frequency_mhz)
    if index < 0 or index >= n:
        return 0.0
    left = index
    while left > 0 and spectrum_db[left - 1] > noise_db[left - 1]:
        left -= 1
    right = index
    while right + 1 < n and spectrum_db[right + 1] > noise_db[right + 1]:
        right += 1
    seg = slice(left, right + 1)
    excess = np.power(10.0, (np.asarray(spectrum_db[seg], float)
                             - np.asarray(noise_db[seg], float)) / 10.0) - 1.0
    excess = np.clip(excess, 0.0, None)
    total = float(excess.sum())
    if total <= 0.0:
        return 0.0
    cumulative = np.cumsum(excess)
    half = beta_percent / 2.0 / 100.0
    low_index = int(np.searchsorted(cumulative, total * half))
    high_index = int(np.searchsorted(cumulative, total * (1.0 - half)))
    low_index = min(max(low_index, 0), len(cumulative) - 1)
    high_index = min(max(high_index, 0), len(cumulative) - 1)
    return float((frequency_mhz[left + high_index] - frequency_mhz[left + low_index]) * 1000.0)


def range_for(frequency_mhz, ranges):
    """Диапазон, покрывающий частоту, или None."""
    for signature in ranges:
        if signature["from_mhz"] <= frequency_mhz <= signature["to_mhz"]:
            return signature
    return None


def _within(value, low, high):
    if low is not None and value < low:
        return False
    if high is not None and value > high:
        return False
    return True


def matches(peak, frequency_mhz, spectrum_db, noise_db, signature):
    """Проходит ли сигнал ВСЕ включённые критерии сигнатуры (И). Пустая сигнатура — да."""
    snr = peak.snr_db
    # Критерий «Порог пика».
    if signature.get("min_peak_db") is not None and snr < signature["min_peak_db"]:
        return False
    if signature.get("max_level_db") is not None and snr > signature["max_level_db"]:
        return False
    # Критерий «Ширина над полкой» (включён, если заданы обе границы).
    width_min, width_max = signature.get("width_min_khz"), signature.get("width_max_khz")
    if width_min is not None and width_max is not None:
        level = signature.get("min_level_db") or 0.0
        width = level_width_khz(peak.index, frequency_mhz, spectrum_db, noise_db, level)
        if not (width_min <= width <= width_max):
            return False
    # Критерий «Ширина по x-дБ» (SM.328).
    x_db = signature.get("xdb_level_db")
    if x_db is not None:
        bx = xdb_bandwidth_khz(peak.index, frequency_mhz, spectrum_db, x_db)
        if not _within(bx, signature.get("xdb_min_khz"), signature.get("xdb_max_khz")):
            return False
    # Критерий «Занимаемая полоса β%» (SM.328).
    beta = signature.get("occupied_beta_percent")
    if beta is not None:
        occupied = occupied_bandwidth_khz(peak.index, frequency_mhz, spectrum_db, noise_db, beta)
        if not _within(occupied, signature.get("occupied_min_khz"),
                       signature.get("occupied_max_khz")):
            return False
    return True


def matches_range(peak, frequency_mhz, spectrum_db, noise_db, signature, templates=None):
    """Проходит ли сигнал условия диапазона.

    Если у диапазона отмечены фильтры-шаблоны (`filters`), сигнал «свой», когда подходит
    ПОД ЛЮБОЙ из них (ИЛИ). Иначе — по собственному набору критериев диапазона (И).
    """
    filters = signature.get("filters") or []
    if filters:
        library = templates or {}
        for name in filters:
            template = library.get(name)
            if template is None:
                continue
            resolved = normalize_signature(template)
            if resolved is not None and matches(peak, frequency_mhz, spectrum_db, noise_db, resolved):
                return True
        return False
    return matches(peak, frequency_mhz, spectrum_db, noise_db, signature)


def classify_peaks(peaks, frequency_mhz, spectrum_db, noise_db, ranges, templates=None):
    """Для каждого пика вернуть True (помечать зелёным) / False (серым).

    Пик внутри диапазона — по отмеченным фильтрам (ИЛИ) или его критериям (И);
    вне всех диапазонов — всегда True. Если диапазонов нет, все пики True.
    """
    ordered = sort_ranges(ranges)
    result = []
    for peak in peaks:
        signature = range_for(peak.frequency_mhz, ordered)
        if signature is None:
            result.append(True)
        else:
            result.append(matches_range(peak, frequency_mhz, spectrum_db, noise_db,
                                         signature, templates))
    return result
