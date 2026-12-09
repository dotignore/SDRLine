"""Min/max display envelope; analysis always uses the full-resolution arrays."""
import logging
import numpy as np
from matplotlib.path import Path

log = logging.getLogger(__name__)  # пишется в logs/view_iq.log через перехват в startup_log


def envelope_indices(values, first, stop, buckets):
    count = stop-first
    if count <= 2*buckets:
        return np.arange(first, stop)
    width = int(np.ceil(count / buckets))
    full = count // width
    blocks = np.asarray(values[first:first+full*width]).reshape(full, width)
    starts = first+np.arange(full)*width
    selected = np.r_[starts+blocks.argmin(axis=1), starts+blocks.argmax(axis=1),
                     np.arange(first+full*width, stop), first, stop-1]
    return np.unique(selected)


class SpectrumDisplay:
    def __init__(self, axes, frequency, power, baseline, threshold_db=3.0, merge_db=1.0):
        self.axes = axes
        self.frequency, self.power, self.baseline = frequency, power, baseline
        self.threshold_db, self.merge_db = threshold_db, merge_db
        # Градиентная заливка под линией спектра — вид «как SDR#»: вертикальный градиент
        # (тёмный снизу → синий у линии), обрезанный по площади под огибающей.
        # imshow с extent переустанавливает лимиты осей — сохраняем и возвращаем xlim вызвавшего.
        xlim0 = axes.get_xlim()
        grad = np.empty((256, 1, 4), dtype=float)
        grad[:, 0, :3] = (0x59 / 255, 0xb9 / 255, 0xf4 / 255)
        grad[:, 0, 3] = np.linspace(0.0, 0.42, 256)      # прозрачно внизу → насыщенно вверху
        self.fill_image = axes.imshow(grad, aspect='auto', origin='lower',
                                      extent=(0, 1, 0, 1), zorder=1.9, interpolation='bilinear')
        axes.set_xlim(xlim0)
        self.spectrum_line, = axes.plot([], [], color='#8fd0ff', linewidth=.9, zorder=2.2)
        self.median_line, = axes.plot([], [], color='#ffac5b', linewidth=1.5)
        self.threshold_line, = axes.plot([], [], color='#ffac5b', linewidth=.7,
                                         linestyle=(0, (4, 3)), alpha=.45)
        self.merge_line, = axes.plot([], [], color='#ffac5b', linewidth=.7,
                                     linestyle=(0, (1, 3)), alpha=.45)
        low = min(float(power.min()), float(baseline.min()))
        high = max(float(power.max()), float(baseline.max()))
        margin = max(1., .08*(high-low))
        axes.set_ylim(low-margin, high+margin)
        self.connections = [axes.callbacks.connect('xlim_changed', self.update),
            axes.figure.canvas.mpl_connect('resize_event', self.update)]
        log.info("SpectrumDisplay создан: %d точек, диапазон %.1f–%.1f МГц",
                 len(frequency), float(frequency[0]), float(frequency[-1]))
        self.update()

    def update(self, event=None):
        if getattr(self, "_in_update", False):
            return   # set_extent дёргает set_xlim → xlim_changed → этот же update: не зациклиться
        self._in_update = True
        try:
            self._update_impl()
        finally:
            self._in_update = False

    def _update_impl(self):
        left, right = sorted(self.axes.get_xlim())
        first = max(0, int(np.searchsorted(self.frequency, left))-1)
        stop = min(len(self.frequency), int(np.searchsorted(self.frequency, right))+1)
        if stop <= first:
            return
        buckets = max(200, min(4000, int(self.axes.bbox.width)))
        selected = envelope_indices(self.power, first, stop, buckets)
        xs, ys = self.frequency[selected], self.power[selected]
        self.spectrum_line.set_data(xs, ys)
        # Заливка: градиент на весь видимый прямоугольник, обрезанный по площади под огибающей.
        # extent берём РОВНО как текущие xlim/ylim — set_extent заодно переустановит их в те же
        # значения (границы не поедут), а рекурсию ловит _in_update.
        xlo, xhi = self.axes.get_xlim()
        ylo, yhi = self.axes.get_ylim()
        if len(xs) >= 2 and xhi > xlo and yhi > ylo:
            self.fill_image.set_extent((xlo, xhi, ylo, yhi))
            verts = np.vstack([np.column_stack([xs, ys]),
                               [[xs[-1], ylo], [xs[0], ylo]]])
            self.fill_image.set_clip_path(Path(verts), self.axes.transData)
        median_indices = np.unique(np.linspace(first, stop-1, min(stop-first, 2*buckets), dtype=int))
        self.median_line.set_data(self.frequency[median_indices], self.baseline[median_indices])
        self.threshold_line.set_data(self.frequency[median_indices],
                                     self.baseline[median_indices] + self.threshold_db)
        self.merge_line.set_data(self.frequency[median_indices],
                                 self.baseline[median_indices] + self.merge_db)
        log.debug("update: диапазон %.4f–%.4f МГц, точек %d/%d",
                  left, right, len(selected), len(self.frequency))
