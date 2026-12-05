"""Нижняя панель параметров сигналов с прокруткой независимо от спектра."""

from matplotlib.widgets import Slider
from viewer_config import DEFAULTS


class SignalTable:
    def __init__(self, figure, peaks, rows_per_page=8, font_size=9,
                 background="#101722", foreground="#d9e3ef", border="#334155",
                 show_parameters=None, font_family="DejaVu Sans", enabled=True, bandwidths_khz=None):
        self.figure = figure
        self.peaks = sorted(peaks, key=lambda p: p.frequency_mhz)
        self.rows_per_page = rows_per_page
        self.font_size = font_size
        self.font_family = font_family
        self.bandwidths_khz = sorted(DEFAULTS["signal_bandwidths_khz"]
                                    if bandwidths_khz is None else bandwidths_khz)
        self.show_parameters = show_parameters if show_parameters is not None else {
            "frequency": True, "snr": True, "in_band_percent": True}
        self.enabled = enabled and any(self.show_parameters.values())
        self.background, self.foreground, self.border = background, foreground, border
        self.first_row = 0
        self.on_select = None
        self.maximum_first_row = max(0, len(self.peaks) - rows_per_page)
        self.axes = figure.add_axes((0.07, 0.045, 0.86, 0.275))
        self.axes.set_axis_off()
        self.slider_axes = figure.add_axes((0.95, 0.045, 0.013, 0.275))
        self.slider_axes.set_facecolor(background)
        self.slider = Slider(self.slider_axes, "", 0, max(1, self.maximum_first_row),
                             valinit=self.maximum_first_row, valstep=1, orientation="vertical",
                             color="#59b9f4", track_color=border,
                             handle_style=dict(facecolor=foreground, edgecolor=border))
        self.slider.valtext.set_visible(False)
        self.slider_axes.set_visible(self.maximum_first_row > 0)
        self.slider.on_changed(self._on_slider)
        self.table = None
        self.visible_peaks = []
        self._render()
        self.axes.set_visible(self.enabled)
        self.scroll_connection = figure.canvas.mpl_connect("scroll_event", self._on_scroll)
        self.click_connection = figure.canvas.mpl_connect("button_press_event", self._on_click)

    def set_peaks(self, peaks):
        """Заменить набор сигналов и перерисовать таблицу (после перепоиска)."""
        self.enabled = self.enabled and any(self.show_parameters.values())
        self.peaks = sorted(peaks, key=lambda p: p.frequency_mhz)
        self.first_row = 0
        self.maximum_first_row = max(0, len(self.peaks) - self.rows_per_page)
        self.slider.valmax = max(1, self.maximum_first_row)
        self.slider_axes.set_ylim(0, self.slider.valmax)
        self.slider.eventson = False
        try:
            self.slider.set_val(self.maximum_first_row)
        finally:
            self.slider.eventson = True
        self.slider_axes.set_visible(self.enabled and self.maximum_first_row > 0)
        self._render()
        self.axes.set_visible(self.enabled)

    def _on_click(self, event):
        if event.inaxes is not self.axes or event.button != 1 or self.table is None or self.on_select is None:
            return
        renderer = self.figure.canvas.get_renderer()
        for row, peak in enumerate(self.visible_peaks, 1):
            cells = [cell for (r, _), cell in self.table.get_celld().items() if r == row]
            if any(cell.get_window_extent(renderer).contains(event.x, event.y) for cell in cells):
                self.on_select(peak)
                return

    def set_layout(self, bottom, height):
        self.axes.set_position((0.07, bottom, 0.86, height))
        self.slider_axes.set_position((0.95, bottom, 0.013, height))
        row_height_pixels = self.font_size * self.figure.dpi / 72 * 1.9
        rows = max(1, min(max(1, len(self.peaks)),
                          int(height * self.figure.bbox.height / row_height_pixels) - 1))
        if rows != self.rows_per_page:
            self.rows_per_page = rows
            self.maximum_first_row = max(0, len(self.peaks) - rows)
            self.first_row = min(self.first_row, self.maximum_first_row)
            self.slider.valmax = max(1, self.maximum_first_row)
            self.slider_axes.set_ylim(0, self.slider.valmax)
            self.slider.eventson = False
            try:
                self.slider.set_val(self.maximum_first_row - self.first_row)
            finally:
                self.slider.eventson = True
        self._render()
        self.axes.set_visible(self.enabled)
        self.slider_axes.set_visible(self.enabled and self.maximum_first_row > 0)

    def _on_slider(self, value):
        first = self.maximum_first_row - int(round(value))
        if first != self.first_row:
            self.first_row = first
            self._render()
            self.figure.canvas.draw_idle()

    def _on_scroll(self, event):
        if not self.enabled or event.inaxes not in (self.axes, self.slider_axes) or self.maximum_first_row == 0:
            return
        steps = getattr(event, "step", 0)
        if not steps:
            steps = 1 if event.button == "up" else -1 if event.button == "down" else 0
        first = min(self.maximum_first_row, max(0, self.first_row - int(steps)))
        self.slider.set_val(self.maximum_first_row - first)

    def _render(self):
        if self.table is not None:
            self.table.remove()
            self.table = None
        if not self.enabled:
            return
        self.visible_peaks = self.peaks[self.first_row:self.first_row + self.rows_per_page]
        rows = []
        for peak in self.visible_peaks:
            percentages = [peak.band_percentages.get(width) for width in self.bandwidths_khz]
            width = peak.measured_width_khz
            rows.append([f"{peak.frequency_mhz:.6f}", f"{peak.snr_db:.2f}",
                         *[f"{percent:.1f}" if percent is not None else "—" for percent in percentages],
                         f"{width:.1f}".replace(".", ",") if width is not None else "—"])
        if not self.peaks:
            rows = [["Сигналы не найдены", *["—"] * (len(self.bandwidths_khz) + 2)]]
        headers = ["Частота, МГц", "SNR, дБ",
                   *[f"{width:g}".replace(".", ",") + " кГц, %" for width in self.bandwidths_khz],
                   "Ширина сигнала, кГц"]
        fields = ["frequency", "snr", *["in_band_percent"] * len(self.bandwidths_khz), "signal_width"]
        indices = [i for i, name in enumerate(fields)
                   if self.show_parameters.get(name, True)]
        rows = [[row[i] for i in indices] for row in rows]
        headers = [headers[i] for i in indices]
        # Компактные ячейки: размер шрифта и строк не растягивается по всей панели.
        points_to_pixels = self.figure.dpi / 72
        row_height = self.font_size * points_to_pixels * 1.9
        height = min(1, row_height * (len(rows) + 1) / max(1, self.axes.bbox.height))
        column_widths = [max(len(header), *(len(row[i]) for row in rows)) * self.font_size
                         * points_to_pixels * 0.65 + 20 for i, header in enumerate(headers)]
        total_width = sum(column_widths)
        width = min(1, total_width / max(1, self.axes.bbox.width))
        self.table = self.axes.table(
            cellText=rows, colLabels=headers, cellLoc="center", colLoc="center",
            colWidths=[w / total_width for w in column_widths], bbox=(0, 1 - height, width, height))
        self.table.auto_set_font_size(False)
        self.table.set_fontsize(self.font_size)
        for (row, column), cell in self.table.get_celld().items():
            cell.set_edgecolor(self.border)
            cell.set_linewidth(0.6)
            cell.set_facecolor("#223147" if row == 0 else "#151f2d" if row % 2 else self.background)
            cell.get_text().set_color(self.foreground if row == 0 else "#83e6b7")
            cell.get_text().set_fontfamily(self.font_family)
            if row == 0:
                cell.get_text().set_weight("bold")
