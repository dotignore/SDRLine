"""Перетаскиваемый разделитель панелей с сохранением пропорции в JSON."""

import json
import math
from pathlib import Path
import sys
from matplotlib.backend_bases import MouseButton, MouseEvent
from matplotlib.backend_tools import Cursors


class PanelLayout:
    def __init__(self, figure, spectrum_axes, checkbox_axes, signal_table,
                 settings_path, default_ratio=0.20):
        self.figure = figure
        self.spectrum_axes = spectrum_axes
        self.checkbox_axes = checkbox_axes
        self.signal_table = signal_table
        self.settings_path = Path(settings_path)
        self.settings = {}
        self.ratio = default_ratio
        self.dragging = False
        self.dirty = False
        self.pending_settings = {}
        self.native_widget = None
        self.native_bindings = []
        try:
            loaded = json.loads(self.settings_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                self.settings = loaded
                value = loaded.get("spectrum_height_ratio", default_ratio)
                if isinstance(value, (float, int)) and not isinstance(value, bool) and math.isfinite(value):
                    self.ratio = min(0.85, max(0.15, value))
        except (OSError, ValueError):
            pass
        self.separator = figure.add_axes((0.07, 0.5, 0.91, 0.012), zorder=10)
        self.separator.set_facecolor("#26394f")
        self.separator.set(xlim=(0, 1), ylim=(0, 1), xticks=[], yticks=[])
        self.separator.set_navigate(False)
        for spine in self.separator.spines.values():
            spine.set_visible(False)
        self.separator.plot([0.47, 0.53], [0.5, 0.5], color="#91abc6", lw=2.5)
        canvas = figure.canvas
        self.connections = [
            canvas.mpl_connect("button_press_event", self.on_press),
            canvas.mpl_connect("motion_notify_event", self.on_motion),
            canvas.mpl_connect("button_release_event", self.on_release),
            canvas.mpl_connect("resize_event", self.on_resize),
            canvas.mpl_connect("close_event", self.on_close),
        ]
        # Tk перехватывает реальное движение с зажатой кнопкой, в том числе за
        # пределами узкой полосы разделителя. Одного inaxes для этого недостаточно.
        if hasattr(canvas, "get_tk_widget"):
            self.native_widget = canvas.get_tk_widget()
            for sequence, callback in (("<ButtonPress-1>", self._native_press),
                                        ("<B1-Motion>", self._native_motion),
                                        ("<ButtonRelease-1>", self._native_release)):
                binding = self.native_widget.bind(sequence, callback, add="+")
                self.native_bindings.append((sequence, binding))
        self.apply()

    def apply(self):
        bottom, top = 0.04, 0.98
        divider = top - self.ratio * (top - bottom)
        # Отступы в пикселях сохраняют место для подписей осей при любом размере окна.
        pixel_height = max(1, self.figure.bbox.height)
        label_gap = 32 / pixel_height
        checkbox_height = 24 / pixel_height
        separator_height = 14 / pixel_height
        self.spectrum_axes.set_position((0.07, divider + label_gap, 0.91,
                                        max(0.01, top - divider - label_gap)))
        self.separator.set_position((0.07, divider - separator_height / 2, 0.91, separator_height))
        controls = (self.checkbox_axes if isinstance(self.checkbox_axes, (list, tuple))
                    else [self.checkbox_axes])
        for i, control in enumerate(controls):
            width = 0.91 / len(controls)
            control.set_position((0.07 + i * width, divider - checkbox_height - 12 / pixel_height,
                                  width, checkbox_height))
        # Без нижних контролов таблица поднимается выше, но не под сам разделитель:
        # оставляем зазор ниже его нижнего края, иначе ручка-грип налезает на шапку.
        reserve = ((checkbox_height + 20 / pixel_height) if controls
                   else separator_height / 2 + 14 / pixel_height)
        table_top = divider - reserve
        self.signal_table.set_layout(bottom, max(0.03, table_top - bottom))

    def on_press(self, event):
        if event.button == MouseButton.LEFT and self._over_separator(event.x, event.y):
            self._start_drag()

    def _over_separator(self, x, y):
        if x is None or y is None:
            return False
        box = self.separator.bbox
        return box.x0 <= x <= box.x1 and box.y0 - 5 <= y <= box.y1 + 5

    def _start_drag(self):
        self.dragging = True
        self.separator.set_facecolor("#4b779b")
        self.figure.canvas.grab_mouse(self.separator)
        self.figure.canvas.set_cursor(Cursors.RESIZE_VERTICAL)
        if self.native_widget is not None:
            self.native_widget.grab_set()
        self.figure.canvas.draw_idle()

    def _native_coordinates(self, event):
        widget = self.native_widget
        return (event.x * self.figure.bbox.width / max(1, widget.winfo_width()),
                (widget.winfo_height() - event.y) * self.figure.bbox.height / max(1, widget.winfo_height()))

    def _native_press(self, event):
        x, y = self._native_coordinates(event)
        if self._over_separator(x, y):
            if not self.dragging:
                self._start_drag()
            return "break"

    def _native_motion(self, event):
        if self.dragging:
            _, y = self._native_coordinates(event)
            self._move_to(y)
            return "break"
        # Tk выбирает более конкретный <B1-Motion> вместо стандартного <Motion>
        # Matplotlib. Вне перетаскивания разделителя передаем событие навигации
        # спектра и штатным инструментам, иначе горизонтальный drag не работает.
        x, y = self._native_coordinates(event)
        canvas = self.figure.canvas
        motion = MouseEvent("motion_notify_event", canvas, x, y,
                            buttons={MouseButton.LEFT}, guiEvent=event)
        canvas.callbacks.process("motion_notify_event", motion)

    def _native_release(self, event):
        if self.dragging:
            self.on_release(event)
            return "break"

    def on_motion(self, event):
        if not self.dragging:
            if self._over_separator(event.x, event.y):
                self.figure.canvas.set_cursor(Cursors.RESIZE_VERTICAL)
            return
        self._move_to(event.y)

    def _move_to(self, pixel_y):
        if pixel_y is None:
            return
        divider = pixel_y / max(1, self.figure.bbox.height)
        ratio = min(0.85, max(0.15, (0.98 - divider) / (0.98 - 0.04)))
        if ratio != self.ratio:
            self.ratio = ratio
            self.dirty = True
            self.apply()
            self.figure.canvas.draw_idle()

    def on_release(self, event):
        if self.dragging:
            self.dragging = False
            self.figure.canvas.release_mouse(self.separator)
            if self.native_widget is not None and self.native_widget.grab_current() is self.native_widget:
                self.native_widget.grab_release()
            self.figure.canvas.set_cursor(Cursors.POINTER)
            self.separator.set_facecolor("#26394f")
            self.save()
            self.figure.canvas.draw_idle()

    def on_resize(self, event):
        self.apply()
        self.figure.canvas.draw_idle()

    def on_close(self, event):
        if self.dragging:
            self.on_release(event)
        self.save()

    def save(self):
        if not self.dirty:
            return
        # Сохраняем настройки шрифтов, даже если JSON редактировался при открытом окне.
        try:
            latest = json.loads(self.settings_path.read_text(encoding="utf-8"))
            if isinstance(latest, dict):
                self.settings.update(latest)
        except (OSError, ValueError):
            pass
        self.settings.update(self.pending_settings)
        self.settings["spectrum_height_ratio"] = round(self.ratio, 6)
        temporary_path = self.settings_path.with_suffix(".json.tmp")
        try:
            temporary_path.write_text(json.dumps(self.settings, indent=2) + "\n", encoding="utf-8")
            temporary_path.replace(self.settings_path)
            self.dirty = False
            self.pending_settings.clear()
        except OSError as exc:
            print(f"Cannot save viewer settings: {exc}", file=sys.stderr)

    def set_setting(self, name, value):
        self.pending_settings[name] = value
        self.dirty = True
        self.save()
