"""Поиск спектральных пиков и проверка двух точек относительно шумовой полки."""

from dataclasses import dataclass
import numpy as np
from scipy.signal import find_peaks
from scipy.integrate import trapezoid
from viewer_config import DEFAULTS, parse_bandwidth_rules


@dataclass(frozen=True)
class SignalPeak:
    index: int
    frequency_mhz: float
    power_db: float
    noise_db: float
    left_excess_db: float
    right_excess_db: float
    in_band_percent: float | None = None
    signal_left_mhz: float | None = None
    signal_right_mhz: float | None = None
    in_band_6_25_percent: float | None = None
    in_band_25_percent: float | None = None
    band_power_percent: tuple | None = None
    band_rules: tuple | None = None

    @property
    def band_percentages(self):
        if self.band_power_percent is not None:
            return dict(self.band_power_percent)
        # Совместимость с ранее созданными объектами и сохраненными параметрами.
        return dict(zip(DEFAULTS["signal_bandwidths_khz"],
                        (self.in_band_6_25_percent, self.in_band_percent, self.in_band_25_percent)))

    @property
    def snr_db(self):
        """Оценка SNR по превышению спектрального пика над медианным фоном."""
        return self.power_db - self.noise_db

    @property
    def measured_width_khz(self):
        """Фактическая ширина сигнала по уровню шумового фона (без классификации)."""
        if self.signal_left_mhz is None or self.signal_right_mhz is None:
            return None
        return (self.signal_right_mhz - self.signal_left_mhz) * 1000.0

    @property
    def signal_width_khz(self):
        """Первая полоса, соответствующая своим границам процентов из JSON."""
        percentages = self.band_percentages
        rules = self.band_rules if self.band_rules is not None else tuple(
            (width, 80.0, 100.0) for width in percentages)
        for width, minimum, maximum in sorted(rules):
            percent = percentages.get(width)
            if percent is not None and minimum <= percent <= maximum:
                return width
        return None


def in_band_power(frequency_mhz, spectrum_db, noise_db, peak_index, half_width_mhz):
    """Доля мощности сверх фона в полосе относительно всего участка над медианой.

    Границы сигнала — ближайшие пересечения с медианой слева и справа от пика.
    Интегрируем линейную мощность, а не площадь графика в дБ. Частотные границы
    интерполируются, поэтому край полосы может попадать между отсчетами FFT.
    """
    f, y, floor = [np.asarray(a, dtype=float) for a in (frequency_mhz, spectrum_db, noise_db)]
    reference = max(float(np.max(y)), float(np.max(floor)))
    excess = 10.0 ** ((y - reference) / 10) - 10.0 ** ((floor - reference) / 10)
    if excess[peak_index] <= 0:
        return 0.0, float(f[peak_index]), float(f[peak_index])
    first = last = peak_index
    while first > 0 and excess[first - 1] > 0:
        first -= 1
    while last + 1 < len(f) and excess[last + 1] > 0:
        last += 1
    x = f[first:last + 1].copy()
    power = excess[first:last + 1].copy()
    if first > 0:
        fraction = -excess[first - 1] / (excess[first] - excess[first - 1])
        crossing = f[first - 1] + fraction * (f[first] - f[first - 1])
        x, power = np.r_[crossing, x], np.r_[0.0, power]
    if last + 1 < len(f):
        fraction = excess[last] / (excess[last] - excess[last + 1])
        crossing = f[last] + fraction * (f[last + 1] - f[last])
        x, power = np.r_[x, crossing], np.r_[power, 0.0]
    total_power = trapezoid(power, x)
    lower = max(x[0], f[peak_index] - half_width_mhz)
    upper = min(x[-1], f[peak_index] + half_width_mhz)
    interior = (x > lower) & (x < upper)
    band_x = np.r_[lower, x[interior], upper]
    band_power = np.interp(band_x, x, power)
    included_power = trapezoid(band_power, band_x)
    percent = 100.0 * included_power / total_power if total_power > 0 else 0.0
    return float(np.clip(percent, 0, 100)), float(x[0]), float(x[-1])


def level_crossing_frequency(f, excess, level, inside, outside):
    """Частота, на которой превышение над фоном пересекает `level`.

    Между отсчётом `inside` (внутри сигнала, excess >= level) и соседним
    `outside` (снаружи, excess < level) линейно интерполируем точку перехода.
    """
    delta = excess[inside] - excess[outside]
    if delta == 0:
        return float(f[inside])
    weight = (excess[inside] - level) / delta
    return float(f[inside] + weight * (f[outside] - f[inside]))


def detect_peaks(frequency_mhz, spectrum_db, noise_db, side_offset_khz=6.25,
                 minimum_prominence_db=1.0, minimum_above_noise_db=0.0, bandwidths_khz=None,
                 bandwidth_rules=None, merge_above_noise_db=0.0, minimum_width_khz=0.0,
                 spur_mhz=None, spur_tolerance_khz=0.0):
    """Один сигнал = один маркер по центру участка выше полки+merge.

    Детекция: пик должен превышать полку на `minimum_above_noise_db` (+3 дБ).
    Границы и объединение одного сигнала считаются по более низкому уровню
    `merge_above_noise_db` (+1 дБ): если между пиками спектр не опускается ниже
    этого уровня — это один сигнал. Маркер ставится в центр между левым и правым
    пересечением уровня +merge. Пик у края файла (одна из точек ±side_offset_khz
    вне файла) не помечается. Уровни интерполируются на точную частоту.

    Сигнал с полосой (по уровню шумового фона, signal_left…signal_right) меньше
    `minimum_width_khz` отбрасывается: одиночные выбросы и спуры узкие, реальный
    сигнал имеет полосу.
    """
    f, y, floor = [np.asarray(a, dtype=float) for a in (frequency_mhz, spectrum_db, noise_db)]
    if (f.ndim != 1 or len(f) < 3 or y.shape != f.shape or floor.shape != f.shape
            or not all(np.isfinite(a).all() for a in (f, y, floor)) or not np.all(np.diff(f) > 0)):
        raise ValueError("Нужны конечные массивы одинаковой длины с возрастающей частотой.")
    if (side_offset_khz <= 0 or minimum_prominence_db < 0 or minimum_above_noise_db < 0
            or merge_above_noise_db < 0 or merge_above_noise_db > minimum_above_noise_db
            or minimum_width_khz < 0 or spur_tolerance_khz < 0):
        raise ValueError("Недопустимые параметры поиска пиков.")
    side_offset_mhz = side_offset_khz / 1000.0
    rules = parse_bandwidth_rules(bandwidth_rules if bandwidth_rules is not None else
                                  DEFAULTS["signal_bandwidths_khz"] if bandwidths_khz is None else bandwidths_khz)
    widths = [r["width_khz"] for r in rules]
    excess = y - floor  # превышение спектра над шумовой полкой, дБ
    indices, _ = find_peaks(y, height=floor + minimum_above_noise_db,
                            prominence=minimum_prominence_db)
    # Границы и объединение сигнала — по уровню +merge дБ (ниже порога детекции).
    # find_peaks даёт каждый локальный максимум выше +3 дБ; пики, попавшие в один
    # непрерывный участок выше +merge дБ, — это один сигнал. Маркер ставится по
    # центру этого участка между левым и правым пересечением уровня +merge.
    above_merge = excess > merge_above_noise_db
    island_id = np.cumsum(np.r_[above_merge[0], (~above_merge[:-1]) & above_merge[1:]]) - 1
    groups = {}
    for index in indices:
        groups.setdefault(int(island_id[index]), []).append(int(index))
    # Find each positive island once. Do not copy/exponentiate the whole sweep
    # for every peak and every candidate channel width.
    crossings = np.flatnonzero(y <= floor)
    peaks = []
    for members in groups.values():
        peak_index = max(members, key=lambda i: y[i])  # сильнейший пик сигнала
        if y[peak_index] <= floor[peak_index] + minimum_above_noise_db:
            continue  # Детекция строго выше порога (SNR > minimum_above_noise_db).
        # Границы сигнала: участок выше +merge дБ вокруг пика.
        start = peak_index
        while start > 0 and above_merge[start - 1]:
            start -= 1
        stop_merge = peak_index
        while stop_merge + 1 < len(f) and above_merge[stop_merge + 1]:
            stop_merge += 1
        left_mhz = (level_crossing_frequency(f, excess, merge_above_noise_db, start, start - 1)
                    if start > 0 else float(f[start]))
        right_mhz = (level_crossing_frequency(f, excess, merge_above_noise_db, stop_merge, stop_merge + 1)
                     if stop_merge + 1 < len(f) else float(f[stop_merge]))
        center_mhz = 0.5 * (left_mhz + right_mhz)
        # Ближайший отсчёт к центру — для мощности, SNR и процентов в полосе.
        index = int(np.clip(np.searchsorted(f, center_mhz), 1, len(f) - 1))
        if center_mhz - f[index - 1] <= f[index] - center_mhz:
            index -= 1
        # Края проверяем по самому пику: это он должен иметь обе стороны в файле
        # и хотя бы одну сторону выше медианы (подавление ряби у границ).
        left, right = f[peak_index] - side_offset_mhz, f[peak_index] + side_offset_mhz
        if left < f[0] or right > f[-1]:
            continue
        left_excess = float(np.interp(left, f, y) - np.interp(left, f, floor))
        right_excess = float(np.interp(right, f, y) - np.interp(right, f, floor))
        if left_excess < 0 and right_excess < 0:
            continue
        position = np.searchsorted(crossings, index)
        first = int(crossings[position - 1]) if position else 0
        stop = int(crossings[position]) + 1 if position < len(crossings) else len(f)
        percentages = {}
        for width in widths:
            percent, signal_left, signal_right = in_band_power(
                f[first:stop], y[first:stop], floor[first:stop], index-first, width / 2000)
            percentages[float(width)] = percent
        if (signal_right - signal_left) * 1000.0 < minimum_width_khz:
            continue  # Узкая полоса (по уровню фона) — шумовой выброс/спур, не сигнал.
        legacy_widths = DEFAULTS["signal_bandwidths_khz"]
        peaks.append(SignalPeak(int(index), float(center_mhz), float(y[index]),
                                 float(floor[index]), left_excess, right_excess,
                                 percentages.get(legacy_widths[1]), signal_left, signal_right,
                                 percentages.get(legacy_widths[0]), percentages.get(legacy_widths[2]),
                                 tuple(percentages.items()),
                                 tuple((r["width_khz"], r["min_percent"], r["max_percent"]) for r in rules)))
    # Маска спуров: убрать пики на частотах собственных спуров приёмника,
    # снятых с нагрузкой 50 Ом (детерминированные birdies, а не эфир).
    if spur_mhz is not None and spur_tolerance_khz > 0 and peaks:
        spurs = np.asarray(spur_mhz, dtype=float)
        spurs = np.sort(spurs[np.isfinite(spurs)])
        if len(spurs):
            tol = spur_tolerance_khz / 1000.0
            centers = np.array([p.frequency_mhz for p in peaks])
            pos = np.searchsorted(spurs, centers)
            left = np.clip(pos - 1, 0, len(spurs) - 1)
            right = np.clip(pos, 0, len(spurs) - 1)
            near = (np.abs(spurs[left] - centers) <= tol) | (np.abs(spurs[right] - centers) <= tol)
            peaks = [p for p, drop in zip(peaks, near) if not drop]
    peaks.sort(key=lambda p: p.frequency_mhz)
    return peaks
