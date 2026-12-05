import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.backend_bases import MouseEvent

from panel_layout import PanelLayout
from signal_table import SignalTable
from viewer_config import load_settings
from spectrum_navigation import SpectrumNavigation


class PanelLayoutTests(unittest.TestCase):
    def test_native_button_motion_reaches_horizontal_navigation(self):
        with tempfile.TemporaryDirectory() as directory:
            fig, axes = plt.subplots(figsize=(10, 8))
            self.addCleanup(plt.close, fig)
            axes.set(xlim=(400, 461.4), ylim=(-100, -50))
            controls = fig.add_axes((0, 0, .1, .1))
            layout = PanelLayout(fig, axes, controls, SignalTable(fig, []),
                                  Path(directory) / "settings.json")
            navigation = SpectrumNavigation(axes, .004)
            layout.native_widget = SimpleNamespace(winfo_width=lambda: fig.bbox.width,
                                                    winfo_height=lambda: fig.bbox.height)
            axes.set_xlim(420, 435)
            fig.canvas.draw()
            x, y = axes.transAxes.transform((.5, .5))
            fig.canvas.callbacks.process("button_press_event", MouseEvent(
                "button_press_event", fig.canvas, x, y, button=1))
            self.assertIsNotNone(navigation.drag)
            layout._native_motion(SimpleNamespace(x=x + 50, y=fig.bbox.height - y))
            self.assertLess(axes.get_xlim()[0], 420)
            layout._native_motion(SimpleNamespace(x=x - 50, y=fig.bbox.height - y))
            self.assertGreater(axes.get_xlim()[0], 420)
            self.assertFalse(layout.dragging)
            fig.canvas.callbacks.process("button_release_event", MouseEvent(
                "button_release_event", fig.canvas, x, y, button=1))
            self.assertIsNone(navigation.drag)

    def test_drag_hit_margin_capture_and_persistence(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "viewer_settings.json"
            path.write_text(json.dumps({"peak_label_font_size": 11,
                                        "show_parameters": {"snr": False}}), encoding="utf-8")
            fig, axes = plt.subplots(figsize=(10, 8))
            self.addCleanup(plt.close, fig)
            controls = fig.add_axes((0, 0, .1, .1))
            table = SignalTable(fig, [])
            layout = PanelLayout(fig, axes, controls, table, path)
            fig.canvas.draw()
            x = layout.separator.bbox.x0 + 20
            y = layout.separator.bbox.y1 + 3  # Зона захвата шире видимой полосы.
            press = MouseEvent("button_press_event", fig.canvas, x, y, button=1)
            layout.on_press(press)
            self.assertTrue(layout.dragging)
            self.assertIs(fig.canvas.mouse_grabber, layout.separator)
            target = (.98 - .6 * .94) * fig.bbox.height
            layout.on_motion(MouseEvent("motion_notify_event", fig.canvas, x, target, buttons={1}))
            layout.on_release(MouseEvent("button_release_event", fig.canvas, x, target, button=1))
            self.assertFalse(layout.dragging)
            self.assertIsNone(fig.canvas.mouse_grabber)
            saved = json.loads(path.read_text())
            self.assertAlmostEqual(saved["spectrum_height_ratio"], .6, delta=.002)
            self.assertEqual(saved["peak_label_font_size"], 11)
            self.assertFalse(saved["show_parameters"]["snr"])

    def test_fonts_and_switches_are_validated(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "settings.json"
            path.write_text(json.dumps({"table_font_size": 7, "peak_label_font_size": -1,
                                        "show_peak_labels": False,
                                        "show_parameters": {"snr": False}}))
            settings = load_settings(path)
            self.assertEqual(settings["table_font_size"], 7)
            self.assertEqual(settings["peak_label_font_size"], 8)
            self.assertFalse(settings["show_peak_labels"])
            self.assertFalse(settings["show_parameters"]["snr"])
            self.assertTrue(settings["show_parameters"]["frequency"])


if __name__ == "__main__":
    unittest.main()
