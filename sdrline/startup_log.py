"""Единый лог запуска и работы view_iq.py.

Пишет ВСЁ в один файл view_iq.log рядом со скриптом:
  * собственные сообщения этапов (НАЧАЛО/ГОТОВО/итоги);
  * весь вывод программы и вспомогательных модулей (перехват stdout/stderr —
    любой print() любого модуля попадает в файл);
  * записи стандартного модуля logging (сторонние библиотеки);
  * необработанные исключения (полный traceback).

Файл ОЧИЩАЕТСЯ при каждом запуске (корневой процесс открывает его в режиме "w";
дочерний перезапуск в .venv дописывает, чтобы не затереть начало). Отдельного
файла-логгера не заводим: это и есть логирующий модуль программы.
"""

import atexit
import datetime
import logging
import os
from pathlib import Path
import sys
import threading
import time
import traceback

LOG_DIRNAME = "logs"
LOG_FILENAME = "view_iq.log"


def log_path():
    """Путь к файлу лога: <папка скрипта>/logs/view_iq.log (папка создаётся)."""
    directory = Path(__file__).with_name(LOG_DIRNAME)
    try:
        directory.mkdir(exist_ok=True)
    except OSError:
        pass
    return directory / LOG_FILENAME


class _BufferedFileWriter:
    """Буферизованный файл лога: сбрасывает на диск раз в секунду, а не на каждой записи.

    Использует RLock (реентрантный), чтобы write() мог вызвать _flush_locked() изнутри лока.
    """

    def __init__(self, file, flush_interval=1.0):
        self._file = file
        self._lock = threading.RLock()   # реентрантный — write() вызывает flush() безопасно
        self._flush_interval = flush_interval
        self._last_flush = time.monotonic()

    def _flush_locked(self):
        """Сброс на диск; вызывать только когда лок уже захвачен."""
        self._file.flush()
        self._last_flush = time.monotonic()

    def write(self, text):
        try:
            with self._lock:
                self._file.write(text)
                if time.monotonic() - self._last_flush >= self._flush_interval:
                    self._flush_locked()
        except Exception:  # noqa: BLE001
            pass

    def flush(self):
        try:
            with self._lock:
                self._flush_locked()
        except Exception:  # noqa: BLE001
            pass

    def close(self):
        try:
            with self._lock:
                self._flush_locked()
                self._file.close()
        except Exception:  # noqa: BLE001
            pass

    def __getattr__(self, name):
        return getattr(self._file, name)


class _Tee:
    """Дублирует вывод потока (stdout/stderr) ещё и в буферизованный файл лога."""

    def __init__(self, stream, buf_writer):
        self._stream = stream
        self._buf = buf_writer

    def write(self, text):
        try:
            self._stream.write(text)
        except Exception:  # noqa: BLE001 — консоль не должна ронять программу
            pass
        self._buf.write(text)
        return len(text) if text else 0

    def flush(self):
        try:
            self._stream.flush()
        except Exception:  # noqa: BLE001
            pass
        self._buf.flush()

    def __getattr__(self, name):  # reconfigure(), encoding, isatty и прочее — у исходного потока
        return getattr(self._stream, name)


class StartupLog:
    def __init__(self, enabled=False):
        self.enabled = enabled
        self.started = time.perf_counter()
        self.pending = {}
        self.durations = []
        self.file = None
        self._saved_streams = None
        self._saved_excepthook = None
        if not enabled:
            return
        # Общая шкала времени и признак дочернего процесса сохраняются при
        # перезапуске в локальной .venv через переменную окружения.
        inherited = os.environ.get("SDRLINE_STARTUP_NS", "")
        is_child = inherited.isdigit()
        if is_child:
            self.started = min(self.started, int(inherited) / 1e9)
        else:
            os.environ["SDRLINE_STARTUP_NS"] = str(time.perf_counter_ns())
        self._path = log_path()
        try:
            # Корневой запуск очищает лог ("w"); дочерний (.venv) дописывает ("a").
            raw = self._path.open("a" if is_child else "w", encoding="utf-8")
            self.file = _BufferedFileWriter(raw)
        except OSError:
            self.file = None
        if self.file is not None:
            self._install_capture()
        atexit.register(self.close)
        role = "дочерний .venv" if is_child else "корневой"
        self.message(f"=== Запуск view_iq.py [{role}] ===")
        self.message(f"PID {os.getpid()}; Python {sys.version.split()[0]}; {sys.executable}")
        self.message(f"Платформа: {sys.platform}; рабочая папка: {os.getcwd()}")
        self.message(f"Аргументы: {' '.join(sys.argv)}")
        self.message(f"Лог: {self._path}")

    # ---- Перехват всех потоков вывода, logging и исключений ----
    def _install_capture(self):
        self._saved_streams = (sys.stdout, sys.stderr)
        sys.stdout = _Tee(sys.stdout, self.file)
        sys.stderr = _Tee(sys.stderr, self.file)
        # logging пишет через тот же буферизованный writer — flush раз в секунду.
        # StreamHandler.emit() вызывает flush() после каждой записи; переопределяем,
        # чтобы не сбрасывать на диск на каждом событии.
        class _NoAutoFlushHandler(logging.StreamHandler):
            def emit(self, record):
                try:
                    msg = self.format(record)
                    self.stream.write(msg + self.terminator)
                except Exception:  # noqa: BLE001
                    self.handleError(record)

        handler = _NoAutoFlushHandler(self.file)
        handler.setLevel(logging.INFO)
        handler.setFormatter(logging.Formatter(
            "[%(asctime)s.%(msecs)03d] [%(levelname)s] [%(name)s] %(message)s",
            datefmt="%H:%M:%S"))
        root = logging.getLogger()
        root.setLevel(logging.INFO)
        root.addHandler(handler)
        # Болтливые библиотеки приглушаем, чтобы лог оставался читаемым.
        for noisy in ("matplotlib", "PIL", "fontTools"):
            logging.getLogger(noisy).setLevel(logging.WARNING)
        logging.captureWarnings(True)
        self._log_handler = handler
        # Необработанные исключения — с полным трейсбеком в лог.
        self._saved_excepthook = sys.excepthook

        def hook(exc_type, exc, tb):
            try:
                text = "".join(traceback.format_exception(exc_type, exc, tb))
                self.message("НЕОБРАБОТАННОЕ ИСКЛЮЧЕНИЕ:\n" + text)
            except Exception:  # noqa: BLE001
                pass
            if self._saved_excepthook:
                self._saved_excepthook(exc_type, exc, tb)

        sys.excepthook = hook

    def _stamp(self):
        wall = datetime.datetime.now().strftime("%H:%M:%S.%f")[:-3]
        return f"[{wall}] [+{time.perf_counter() - self.started:8.3f} с]"

    def message(self, text):
        if not self.enabled:
            return
        # print идёт в (перехваченный) stdout → дублируется в файл автоматически.
        print(f"{self._stamp()} [view_iq] {text}", flush=True)

    def begin(self, name):
        if self.enabled:
            self.pending[name] = time.perf_counter()
            self.message(f"НАЧАЛО: {name}")

    def end(self, name, details=""):
        if not self.enabled:
            return
        start = self.pending.pop(name, None)
        elapsed = 0.0 if start is None else time.perf_counter() - start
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
        # Вернуть потоки и снять перехват, затем закрыть файл.
        try:
            if self._saved_streams is not None:
                sys.stdout, sys.stderr = self._saved_streams
                self._saved_streams = None
            if self._saved_excepthook is not None:
                sys.excepthook = self._saved_excepthook
                self._saved_excepthook = None
            handler = getattr(self, "_log_handler", None)
            if handler is not None:
                logging.getLogger().removeHandler(handler)
                self._log_handler = None
        except Exception:  # noqa: BLE001
            pass
        if self.file is not None:
            try:
                self.file.close()
            except Exception:  # noqa: BLE001
                pass
            self.file = None
