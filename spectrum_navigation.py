"""Увеличение частотной шкалы колесом и перемещение левой кнопкой мыши."""

import numpy as np
from matplotlib.backend_bases import MouseButton


class SpectrumNavigation:
    def __init__(self, axes, frequency_step_mhz, zoom_factor=1.25):
        self.axes = axes
        self.canvas = axes.figure.canvas
        self.full_limits = axes.get_xlim()
        self.minimum_span = min(frequency_step_mhz * 8,
                                self.full_limits[1] - self.full_limits[0])
        self.zoom_factor = zoom_factor
        self.drag = None
        self.connections = [
            self.canvas.mpl_connect("scroll_event", self.on_scroll),
            self.canvas.mpl_connect("button_press_event", self.on_press),
            self.canvas.mpl_connect("motion_notify_event", self.on_motion),
            self.canvas.mpl_connect("button_release_event", self.on_release),
            self.canvas.mpl_connect("figure_leave_event", self.on_release),
        ]
        self._remember()

    def _toolbar_active(self):
        return bool(getattr(getattr(self.canvas, "toolbar", None), "mode", ""))

    def _remember(self):
        toolbar = getattr(self.canvas, "toolbar", None)
        if toolbar is not None:
            toolbar.push_current()

    def _set_limits(self, left, right):
        low, high = self.full_limits
        span = np.clip(right - left, self.minimum_span, high - low)
        left = np.clip(left, low, high - span)
        self.axes.set_xlim(left, left + span)
        self.canvas.draw_idle()

    def on_scroll(self, event):
        if event.inaxes is not self.axes or event.xdata is None or self._toolbar_active():
            return
        self.drag = None
        steps = getattr(event, "step", 0)
        if not steps:
            steps = 1 if event.button == "up" else -1 if event.button == "down" else 0
        if not steps:
            return
        left, right = self.axes.get_xlim()
        span = right - left
        fraction = np.clip((event.xdata - left) / span, 0, 1)
        new_span = np.clip(span * self.zoom_factor ** (-np.clip(steps, -20, 20)),
                           self.minimum_span, self.full_limits[1] - self.full_limits[0])
        new_left = event.xdata - fraction * new_span
        self._set_limits(new_left, new_left + new_span)
        self._remember()

    def on_press(self, event):
        if event.inaxes is not self.axes or event.button != MouseButton.LEFT or self._toolbar_active():
            return
        if event.dblclick:
            self.drag = None
            self._set_limits(*self.full_limits)
            self._remember()
        else:
            # Пиксели и исходные пределы исключают рывки при изменении xdata в процессе drag.
            self.drag = (event.x, self.axes.get_xlim(), self.axes.bbox.width)

    def on_motion(self, event):
        if self.drag is None or event.x is None:
            return
        if self._toolbar_active():
            self.drag = None
            return
        start_pixel, (left, right), pixel_width = self.drag
        shift = (event.x - start_pixel) / pixel_width * (right - left)
        self._set_limits(left - shift, right - shift)

    def on_release(self, event):
        if self.drag is not None:
            self.drag = None
            self._remember()
