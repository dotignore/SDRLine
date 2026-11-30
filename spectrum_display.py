"""Min/max display envelope; analysis always uses the full-resolution arrays."""
import numpy as np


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
        self.spectrum_line, = axes.plot([], [], color='#59b9f4', linewidth=.75)
        self.median_line, = axes.plot([], [], color='#ffac5b', linewidth=1.5)
        # Порог детекции: полка + threshold_db. Тонкая полупрозрачная пунктирная линия.
        self.threshold_line, = axes.plot([], [], color='#ffac5b', linewidth=.7,
                                         linestyle=(0, (4, 3)), alpha=.45)
        # Порог объединения сигнала: полка + merge_db. Тонкая полупрозрачная линия-точки.
        self.merge_line, = axes.plot([], [], color='#ffac5b', linewidth=.7,
                                     linestyle=(0, (1, 3)), alpha=.45)
        low = min(float(power.min()), float(baseline.min()))
        high = max(float(power.max()), float(baseline.max()))
        margin = max(1., .08*(high-low))
        axes.set_ylim(low-margin, high+margin)
        self.connections = [axes.callbacks.connect('xlim_changed', self.update),
            axes.figure.canvas.mpl_connect('resize_event', self.update)]
        self.update()

    def update(self, event=None):
        left, right = sorted(self.axes.get_xlim())
        first = max(0, int(np.searchsorted(self.frequency, left))-1)
        stop = min(len(self.frequency), int(np.searchsorted(self.frequency, right))+1)
        if stop <= first:
            return
        buckets = max(200, min(4000, int(self.axes.bbox.width)))
        selected = envelope_indices(self.power, first, stop, buckets)
        self.spectrum_line.set_data(self.frequency[selected], self.power[selected])
        median_indices = np.unique(np.linspace(first, stop-1, min(stop-first, 2*buckets), dtype=int))
        self.median_line.set_data(self.frequency[median_indices], self.baseline[median_indices])
        self.threshold_line.set_data(self.frequency[median_indices],
                                     self.baseline[median_indices] + self.threshold_db)
        self.merge_line.set_data(self.frequency[median_indices],
                                 self.baseline[median_indices] + self.merge_db)
