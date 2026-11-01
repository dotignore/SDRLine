import unittest

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from matplotlib.backend_bases import MouseEvent

from spectrum_navigation import SpectrumNavigation


class SpectrumNavigationTests(unittest.TestCase):
    def setUp(self):
        self.figure, self.axes = plt.subplots()
        self.axes.set(xlim=(400, 461.4), ylim=(-105, -50))
        self.navigation = SpectrumNavigation(self.axes, 0.004)
        self.figure.canvas.draw()

    def tearDown(self):
        plt.close(self.figure)

    def send(self, name, x=430, y=-80, **kwargs):
        px, py = self.axes.transData.transform((x, y))
        event = MouseEvent(name, self.figure.canvas, px, py, **kwargs)
        self.figure.canvas.callbacks.process(name, event)
        return event

    def test_zoom_preserves_pointer_anchor_and_power_scale(self):
        original = self.axes.get_xlim()
        anchor_fraction = (420 - original[0]) / np.ptp(original)
        self.send("scroll_event", x=420, button="up", step=1)
        left, right = self.axes.get_xlim()
        self.assertAlmostEqual(right - left, np.ptp(original) / 1.25)
        self.assertAlmostEqual((420 - left) / (right - left), anchor_fraction)
        self.assertEqual(self.axes.get_ylim(), (-105, -50))

    def test_drag_and_release(self):
        self.send("scroll_event", button="up", step=3)
        before = self.axes.get_xlim()
        press = self.send("button_press_event", button=1)
        motion = MouseEvent("motion_notify_event", self.figure.canvas,
                            press.x + 50, press.y, buttons={1})
        self.figure.canvas.callbacks.process("motion_notify_event", motion)
        after = self.axes.get_xlim()
        self.assertLess(after[0], before[0])
        self.assertAlmostEqual(np.ptp(before), np.ptp(after))
        self.send("button_release_event", button=1)
        self.send("motion_notify_event", x=440)
        np.testing.assert_allclose(self.axes.get_xlim(), after)

    def test_zoom_limits_and_double_click(self):
        for _ in range(50):
            self.send("scroll_event", button="up", step=10)
        self.assertAlmostEqual(np.ptp(self.axes.get_xlim()), 0.032)
        self.send("button_press_event", button=1, dblclick=True)
        np.testing.assert_allclose(self.axes.get_xlim(), (400, 461.4))
        self.send("scroll_event", button="down", step=-10)
        np.testing.assert_allclose(self.axes.get_xlim(), (400, 461.4))

    def test_events_outside_spectrum_are_ignored(self):
        event = MouseEvent("scroll_event", self.figure.canvas, 0, 0, step=1)
        self.figure.canvas.callbacks.process("scroll_event", event)
        np.testing.assert_allclose(self.axes.get_xlim(), (400, 461.4))


if __name__ == "__main__":
    unittest.main()
