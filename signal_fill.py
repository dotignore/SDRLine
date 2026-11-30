"""Штриховка внутри спектрального сигнала, ограниченная шумовым фоном снизу."""

import numpy as np
from matplotlib.collections import PolyCollection


class VisibleSignalFills(PolyCollection):
    """Skip offscreen and subpixel bands; keep every original polygon for zoom."""
    def __init__(self, polygons, **kwargs):
        super().__init__(polygons, **kwargs)
        self._all_polygons = polygons
        self._left = np.array([p[:, 0].min() for p in polygons])
        self._right = np.array([p[:, 0].max() for p in polygons])
        self._selection = None

    def draw(self, renderer):
        if not self.get_visible():
            return
        left, right = sorted(self.axes.get_xlim())
        minimum_width = (right-left) * .4 / max(1, self.axes.bbox.width)
        selected = np.flatnonzero((self._right >= left) & (self._left <= right) &
                                  (self._right-self._left >= minimum_width))
        if self._selection is None or not np.array_equal(selected, self._selection):
            self.set_verts([self._all_polygons[i] for i in selected])
            self._selection = selected
        super().draw(renderer)


def create_signal_fills(axes, frequency_mhz, spectrum_db, noise_db, peaks,
                        half_width_khz=None, color="#83e6b7", visible=True):
    polygons = []
    f, y, floor = [np.asarray(a) for a in (frequency_mhz, spectrum_db, noise_db)]
    for peak in peaks:
        if half_width_khz is None:
            width = peak.signal_width_khz
            if width is None:  # не классифицирован — рисуем по реальной измеренной ширине
                width = peak.measured_width_khz
            if width is None:
                continue
            half_width = width / 2
        else:
            half_width = half_width_khz
        left = max(f[0], peak.frequency_mhz - half_width / 1000)
        right = min(f[-1], peak.frequency_mhz + half_width / 1000)
        first = np.searchsorted(f, left, side="right")
        stop = np.searchsorted(f, right, side="left")
        x = np.r_[left, f[first:stop], right]
        window = slice(max(0, first-1), min(len(f), stop+1))
        lower = np.interp(x, f[window], floor[window])
        upper = np.minimum(np.interp(x, f[window], y[window]), peak.power_db)
        difference = upper-lower
        edges = np.diff(np.r_[False, difference > 0, False].astype(np.int8))
        for start, stop in zip(np.flatnonzero(edges == 1), np.flatnonzero(edges == -1)):
            xx, lo, hi = x[start:stop], lower[start:stop], upper[start:stop]
            if start:
                weight = -difference[start-1] / (difference[start]-difference[start-1])
                crossing = x[start-1] + weight*(x[start]-x[start-1])
                level = lower[start-1] + weight*(lower[start]-lower[start-1])
                xx, lo, hi = np.r_[crossing, xx], np.r_[level, lo], np.r_[level, hi]
            if stop < len(x):
                weight = difference[stop-1] / (difference[stop-1]-difference[stop])
                crossing = x[stop-1] + weight*(x[stop]-x[stop-1])
                level = lower[stop-1] + weight*(lower[stop]-lower[stop-1])
                xx, lo, hi = np.r_[xx, crossing], np.r_[lo, level], np.r_[hi, level]
            polygons.append(np.column_stack((np.r_[xx, xx[::-1]], np.r_[lo, hi[::-1]])))
    if not polygons:
        return []
    # One artist for the entire sweep, rather than thousands of fill_between
    # artists. Each polygon still has its own classified bandwidth.
    fill = VisibleSignalFills(polygons, facecolor=color, edgecolor=color,
                          alpha=.25, hatch="////", linewidth=.5, zorder=1, visible=visible)
    axes.add_collection(fill, autolim=False)
    return [fill]
