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


def detect_peaks(frequency_mhz, spectrum_db, noise_db, side_offset_khz=6.25,
                 minimum_prominence_db=1.0, minimum_above_noise_db=0.0, bandwidths_khz=None,
                 bandwidth_rules=None):
    """Отбрасываем пик, если ОБЕ боковые точки ниже медианы.

    Если хотя бы одна из точек ±side_offset_khz вне файла, пик не помечается:
    проверить обе стороны нельзя. Боковые уровни и медиана интерполируются
    на точную частоту проверки. Порог prominence подавляет рябь спектра.
    """
    f, y, floor = [np.asarray(a, dtype=float) for a in (frequency_mhz, spectrum_db, noise_db)]
    if (f.ndim != 1 or len(f) < 3 or y.shape != f.shape or floor.shape != f.shape
            or not all(np.isfinite(a).all() for a in (f, y, floor)) or not np.all(np.diff(f) > 0)):
        raise ValueError("Нужны конечные массивы одинаковой длины с возрастающей частотой.")
    if side_offset_khz <= 0 or minimum_prominence_db < 0 or minimum_above_noise_db < 0:
        raise ValueError("Недопустимые параметры поиска пиков.")
    side_offset_mhz = side_offset_khz / 1000.0
    rules = parse_bandwidth_rules(bandwidth_rules if bandwidth_rules is not None else
                                  DEFAULTS["signal_bandwidths_khz"] if bandwidths_khz is None else bandwidths_khz)
    widths = [r["width_khz"] for r in rules]
    indices, _ = find_peaks(y, height=floor + minimum_above_noise_db,
                            prominence=minimum_prominence_db)
    # Find each positive island once. Do not copy/exponentiate the whole sweep
    # for every peak and every candidate channel width.
    crossings = np.flatnonzero(y <= floor)
    peaks = []
    for index in indices:
        if y[index] <= floor[index] + minimum_above_noise_db:
            continue
        left, right = f[index] - side_offset_mhz, f[index] + side_offset_mhz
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
        legacy_widths = DEFAULTS["signal_bandwidths_khz"]
        peaks.append(SignalPeak(int(index), float(f[index]), float(y[index]),
                                 float(floor[index]), left_excess, right_excess,
                                 percentages.get(legacy_widths[1]), signal_left, signal_right,
                                 percentages.get(legacy_widths[0]), percentages.get(legacy_widths[2]),
                                 tuple(percentages.items()),
                                 tuple((r["width_khz"], r["min_percent"], r["max_percent"]) for r in rules)))
    return peaks
