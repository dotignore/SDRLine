"""Замеры запуска без измерения времени, пока пользователь работает с окном."""

import atexit
import os
from pathlib import Path
import sys
import time


class StartupLog:
    def __init__(self, enabled=False):
        self.enabled = enabled
        self.started = time.perf_counter()
        self.pending = {}
        self.durations = []
        self.file = None
        if enabled:
            # Общая шкала времени сохраняется при перезапуске в локальной .venv.
            inherited = os.environ.get("SDRLINE_STARTUP_NS", "")
            if inherited.isdigit():
                self.started = min(self.started, int(inherited) / 1e9)
            else:
                os.environ["SDRLINE_STARTUP_NS"] = str(time.perf_counter_ns())
            try:
                self.file = Path(__file__).with_name("startup.log").open("a", encoding="utf-8")
            except OSError:
                pass
            atexit.register(self.close)
            self.message(f"=== Запуск view_iq.py; PID {os.getpid()}; Python: {sys.executable} ===")

    def message(self, text):
        if not self.enabled:
            return
        line = f"[+{time.perf_counter() - self.started:8.3f} с] {text}"
        print(line, flush=True)
        if self.file is not None:
            self.file.write(line + "\n")
            self.file.flush()

    def begin(self, name):
        if self.enabled:
            self.pending[name] = time.perf_counter()
            self.message(f"НАЧАЛО: {name}")

    def end(self, name, details=""):
        if not self.enabled:
            return
        elapsed = time.perf_counter() - self.pending.pop(name)
        self.durations.append((name, elapsed))
        suffix = f"; {details}" if details else ""
        self.message(f"ГОТОВО: {name} — {elapsed:.3f} с{suffix}")

    def summary(self):
        self.message(f"ЗАПУСК ЗАВЕРШЕН за {time.perf_counter() - self.started:.3f} с. Самые долгие этапы:")
        for name, elapsed in sorted(self.durations, key=lambda item: item[1], reverse=True)[:5]:
            self.message(f"  {elapsed:.3f} с — {name}")

    def arm_first_draw(self, figure, show_summary=True):
        if not self.enabled:
            return
        self.begin("Первая отрисовка графика")

        def completed(event):
            figure.canvas.mpl_disconnect(connection)
            self.end("Первая отрисовка графика")
            if show_summary:
                self.summary()

        connection = figure.canvas.mpl_connect("draw_event", completed)

    def close(self):
        if self.file is not None:
            self.file.close()
            self.file = None
