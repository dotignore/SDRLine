"""Экранное размещение подписей: постоянный шрифт, пересчет при каждом draw."""

import numpy as np
from matplotlib.artist import Artist
from matplotlib.font_manager import FontProperties
from matplotlib.text import Annotation
from matplotlib.transforms import Bbox


class PeakLabels(Artist):
    def __init__(self, axes, peaks, font_size=8, color="#83e6b7", background="#101722",
                 show_parameters=None, font_family="DejaVu Sans"):
        super().__init__()
        self.axes = axes
        self.peaks = peaks
        self.font = FontProperties(size=font_size, family=font_family)
        self.show_parameters = show_parameters if show_parameters is not None else {
            "frequency": True, "snr": True, "in_band_percent": True}
        self.color, self.background = color, background
        self.labels = []
        self.label_boxes = []
        self.set_zorder(5)

    def draw(self, renderer):
        if not self.get_visible():
            return
        ax = self.axes
        area = ax.bbox
        inset = 3 * renderer.points_to_pixels(1)
        self.labels, self.label_boxes = [], []
        xmin, xmax = sorted(ax.get_xlim())
        ymin, ymax = sorted(ax.get_ylim())
        # При широком охвате подписи не читаются и только тормозят рендер — не рисуем.
        if xmax - xmin > 50.0:
            self.stale = False
            return
        visible = [p for p in self.peaks if xmin <= p.frequency_mhz <= xmax
                   and ymin <= p.power_db <= ymax]
        # Самые сильные сигналы получают ближайшие свободные места первыми.
        # Жёсткий лимит 30: каждый Annotation очень дорог (стрелка+текст+рамка).
        capacity = min(30, max(1, int(area.width / 55) * max(1, int(area.height / 160))))
        for peak in sorted(visible, key=lambda p: p.power_db, reverse=True)[:capacity]:
            lines = []
            if self.show_parameters.get("frequency", True):
                lines.append(f"{peak.frequency_mhz:.6f} МГц")
            if self.show_parameters.get("snr", True):
                lines.append(f"SNR {peak.snr_db:.2f} дБ")
            if self.show_parameters.get("in_band_percent", True):
                available = {w: p for w, p in peak.band_percentages.items() if p is not None}
                if available:
                    width = peak.signal_width_khz or max(available)
                    lines.append(f"{width:g} кГц: {available[width]:.1f}%")
            if not lines:
                continue
            text = "\n".join(lines)
            measures = [renderer.get_text_width_height_descent(line, self.font, False)
                        for line in text.splitlines()]
            # После поворота на 90° ширина и высота текста меняются местами.
            width = renderer.points_to_pixels(self.font.get_size_in_points()) * (1.2 * len(measures) + 0.2) + 6
            height = max(m[0] for m in measures) + 10
            px, py = ax.transData.transform((peak.frequency_mhz, peak.power_db))
            low_x, high_x = area.x0 + inset + width / 2, area.x1 - inset - width / 2
            low_y, high_y = area.y0 + inset + height / 2, area.y1 - inset - height / 2
            if low_x > high_x or low_y > high_y:
                continue  # Окно физически меньше одной подписи заданного шрифта.
            xs = np.unique(np.r_[np.clip(px, low_x, high_x),
                                 np.linspace(low_x, high_x, max(2, int(area.width / width)))])
            ys = np.unique(np.r_[np.clip(py + height, low_y, high_y),
                                 np.arange(low_y, high_y + 0.1, height + 5)])
            candidates = sorted(((x, y) for x in xs for y in ys),
                                key=lambda xy: (xy[0] - px) ** 2 + (xy[1] - py - height) ** 2)
            chosen = None
            for x, y in candidates:
                box = Bbox.from_bounds(x - width / 2, y - height / 2, width, height)
                if not any(box.overlaps(other) for other in self.label_boxes):
                    chosen = (x, y, box)
                    break
            if chosen is None:
                # При очень плотном спектре приоритет — сохранить шрифт и границы.
                x, y = np.clip(px, low_x, high_x), np.clip(py + height, low_y, high_y)
                chosen = (x, y, Bbox.from_bounds(x - width / 2, y - height / 2, width, height))
            x, y, box = chosen
            label = Annotation(text, (peak.frequency_mhz, peak.power_db), xycoords="data",
                               xytext=(x, y), textcoords="figure pixels", ha="center", va="center",
                               rotation=90, rotation_mode="default",
                               fontproperties=self.font, color=self.color, annotation_clip=True,
                               bbox=dict(boxstyle="round,pad=0.3", facecolor=self.background,
                                         edgecolor=self.color, linewidth=0.5, alpha=0.94),
                               arrowprops=dict(arrowstyle="-", color=self.color, lw=0.6))
            label.set_figure(ax.figure)
            label.axes = ax
            label.set_clip_path(ax.patch)
            label.draw(renderer)
            self.labels.append(label)
            self.label_boxes.append(box)
        self.stale = False
