"""Склеенный спектр полного IQ-прохода: медиана, пики и параметры сигналов."""

from pathlib import Path
import argparse
import sys
import importlib.util
import subprocess
from startup_log import StartupLog

if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
startup = StartupLog(enabled=__name__ == "__main__")


def ensure_dependencies():
    startup.begin("Проверка окружения Python")
    """При прямом запуске используем зависимости локального окружения."""
    required = ("numpy", "scipy", "matplotlib")
    missing = [name for name in required if importlib.util.find_spec(name) is None]
    if not missing:
        startup.end("Проверка окружения Python")
        return
    local_python = Path(__file__).resolve().parent / ".venv" / (
        "Scripts/python.exe" if sys.platform == "win32" else "bin/python"
    )
    if local_python.is_file() and local_python.resolve() != Path(sys.executable).resolve():
        startup.end("Проверка окружения Python", "перезапуск в .venv")
        raise SystemExit(subprocess.call([
            str(local_python), str(Path(__file__).resolve()), *sys.argv[1:]
        ]))
    print("Missing Python packages: " + ", ".join(missing), file=sys.stderr)
    print("Run view_iq.bat or install: python -m pip install -r requirements.txt",
          file=sys.stderr)
    raise SystemExit(1)


if __name__ == "__main__":
    ensure_dependencies()

startup.begin("Импорт NumPy")
import numpy as np
startup.end("Импорт NumPy")
startup.begin("Импорт модулей интерфейса и обработки")
import noise_methods
from spectrum_navigation import SpectrumNavigation
from signal_peaks import detect_peaks
from signatures import classify_peaks, template_map
from signal_table import SignalTable
from panel_layout import PanelLayout
from peak_labels import PeakLabels
from viewer_config import load_settings, DEFAULTS
from signal_fill import create_signal_fills
from sweep_spectrum import load_sweep
from spectrum_display import SpectrumDisplay
startup.end("Импорт модулей интерфейса и обработки")

# Параметры записи и отображения. Файл содержит int16 LE: I0,Q0,I1,Q1,...
DATA_DIRECTORY = Path(__file__).resolve().parent / "swap"
METADATA_DIRECTORY = Path(__file__).resolve().parent / "metadata"
SAMPLE_RATE_HZ = 61_400_000
CENTER_FREQUENCY_HZ = 430_700_000
ANALOG_BANDWIDTH_HZ = 56_000_000
IQ_SCALE = 2048.0
FFT_SIZE = 16384
FFT_OVERLAP_FRACTION = 0.5
FIGURE_SIZE = (16, 8)
BACKGROUND_COLOR = "#101722"
PLOT_BACKGROUND_COLOR = "#151f2d"
TEXT_COLOR = "#d9e3ef"
GRID_COLOR = "#334155"
ZOOM_FACTOR = 1.25
PEAK_SIDE_OFFSET_KHZ = 6.25  # кГц с каждой стороны, полная ширина 12.5 кГц
PEAK_MIN_PROMINENCE_DB = 1.0  # Подавление мелкой ряби; 0 = все локальные максимумы
PEAK_MIN_ABOVE_NOISE_DB = 3.0  # Строго SNR > 3 дБ относительно медианного фона
PEAK_MERGE_ABOVE_NOISE_DB = 0.5  # Запасной дефолт; фактически берётся из настроек
SIGNAL_TABLE_VISIBLE_ROWS = 8
DEFAULT_SPECTRUM_HEIGHT_RATIO = 0.20  # Верх 20%, низ 80%; затем читается JSON
VIEWER_SETTINGS_FILE = Path(__file__).resolve().with_name("viewer_settings.json")
PEAK_COLOR = "#83e6b7"
UNMATCHED_COLOR = "#7c8794"  # серая штриховка для сигналов, не прошедших сигнатуру
# Цвета «дорисованных» кусочков по проходам накопления (проход 1 — красный, 2 — жёлтый, …).
PASS_COLORS = ["#ff5c5c", "#ffd34d", "#7ee787", "#b088f9", "#ff9f68", "#4cc9f0", "#ff6b9d"]


def vline_segments(peaks, noise_db):
    """Вертикальная линия у каждого сигнала: от полки шума до пика."""
    return [[(p.frequency_mhz, float(noise_db[p.index])), (p.frequency_mhz, p.power_db)]
            for p in peaks]


def read_iq(path):
    startup.begin("Чтение IQ-файла")
    size = path.stat().st_size
    if size == 0 or size % 4:
        raise ValueError("Размер IQ-файла должен быть положительным и кратным 4 байтам.")
    raw = np.fromfile(path, dtype="<i2").reshape(-1, 2)
    startup.end("Чтение IQ-файла", f"{size / 1024**2:.2f} МиБ; {len(raw):,} IQ")
    if len(raw) < FFT_SIZE:
        raise ValueError(f"Для FFT требуется минимум {FFT_SIZE} комплексных отсчетов.")
    startup.begin("Преобразование IQ и проверка перегрузки АЦП")
    iq = np.empty(len(raw), dtype=np.complex64)
    iq.real = raw[:, 0] / IQ_SCALE
    iq.imag = raw[:, 1] / IQ_SCALE
    clipping = np.count_nonzero(np.any((raw <= -2048) | (raw >= 2047), axis=1)) / len(raw)
    startup.end("Преобразование IQ и проверка перегрузки АЦП", f"у предела АЦП: {clipping:.2%}")
    return iq, clipping


def calculate_spectrum(iq):
    startup.begin("Спектр мощности Welch / FFT")
    from scipy import signal  # отложенный импорт — SciPy не нужен до первого вызова
    frequencies, psd = signal.welch(
        iq, fs=SAMPLE_RATE_HZ, window="hann", nperseg=FFT_SIZE,
        noverlap=int(FFT_SIZE * FFT_OVERLAP_FRACTION), detrend=False,
        return_onesided=False, scaling="density", average="mean",
    )
    frequencies = (np.fft.fftshift(frequencies) + CENTER_FREQUENCY_HZ) / 1e6
    psd_db = 10 * np.log10(np.maximum(np.fft.fftshift(psd), np.finfo(np.float32).tiny))
    startup.end("Спектр мощности Welch / FFT", f"FFT {FFT_SIZE}; {len(psd_db):,} частотных точек")
    return frequencies, psd_db


def save_signal_report(spectrum, peaks, widths):
    import csv
    suffix = ".signals.csv" if spectrum.blended else ".raw.signals.csv"
    path = spectrum.manifest.with_name(spectrum.manifest.name.replace(".manifest.jsonl", suffix))
    try:
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(["frequency_mhz", "snr_db", "power_dbfs_hz", "noise_dbfs_hz",
                             "signal_width_khz", *[f"in_{w:g}_khz_percent" for w in widths]])
            for peak in peaks:
                writer.writerow([f"{peak.frequency_mhz:.6f}", f"{peak.snr_db:.3f}",
                    f"{peak.power_db:.3f}", f"{peak.noise_db:.3f}", peak.signal_width_khz,
                    *[peak.band_percentages.get(width) for width in widths]])
        startup.message(f"Параметры {len(peaks)} сигналов сохранены: {path}")
    except OSError as exc:
        startup.message(f"Не удалось сохранить таблицу сигналов: {exc}")


def normalize_noise_floor(psd, step_hz):
    """Двухпроходная нормализация полки шума: 30 МГц/10-й перцентиль, затем 2 МГц
    running_median по очищенному спектру. Возвращает (psd_норм, noise_ref, маскировано).
    Спектр не опускается ниже noise_ref. Вынесено для переиспользования в живом обновлении.
    """
    from scipy.ndimage import percentile_filter
    psd64 = np.asarray(psd, dtype=np.float64)
    mask_w = max(3, int(round(30_000_000 / step_hz)) | 1)
    robust_floor = percentile_filter(psd64, percentile=10, size=mask_w, mode='nearest')
    mask_signal = psd64 > robust_floor + 6.0
    idx = np.arange(len(psd64))
    good = ~mask_signal
    psd_clean = (np.interp(idx, idx[good], psd64[good]) if good.sum() > 10 else robust_floor)
    norm_baseline = noise_methods.running_median(psd_clean, step_hz)
    noise_ref = float(np.median(norm_baseline))
    out = np.maximum(psd64 - norm_baseline + noise_ref, noise_ref).astype(np.float32)
    return out, noise_ref, int(mask_signal.sum())


def attach_full_event_logging(fig, ax):
    """Логировать АБСОЛЮТНО ВСЕ события графика в logs/view_iq.log.

    Перехватывает все события холста matplotlib (включая каждое движение мыши) и
    каждое изменение границ осей (пан по пикселям и каждый кадр зума).
    """
    import logging
    events = logging.getLogger("view_iq.events")
    canvas = fig.canvas

    def describe(event):
        parts = [event.name]
        for attr in ("button", "key", "step", "dblclick"):
            value = getattr(event, attr, None)
            if value is not None and value is not False:
                parts.append(f"{attr}={value}")
        x, y = getattr(event, "x", None), getattr(event, "y", None)
        if x is not None and y is not None:
            parts.append(f"px=({x:.0f},{y:.0f})")
        xd, yd = getattr(event, "xdata", None), getattr(event, "ydata", None)
        if xd is not None and yd is not None:
            parts.append(f"данные=({xd:.4f} МГц, {yd:.2f})")
        width = getattr(event, "width", None)
        height = getattr(event, "height", None)
        if width is not None and height is not None:
            parts.append(f"окно={int(width)}x{int(height)}px")
        return " ".join(parts)

    # Логируем только значимые дискретные события; высокочастотные (движение, рисование,
    # enter/leave) не пишем совсем — они шумят и тормозят. Финал зума/пана пишет навигация.
    import time

    # Кнопки и скрол — сразу. Изменения xlim/ylim — не чаще 1/с.
    _xlim_last = [0.0]

    def handler(event):
        # Игнорируем шумные события целиком.
        if event.name in ("motion_notify_event", "draw_event",
                          "figure_enter_event", "figure_leave_event",
                          "axes_enter_event", "axes_leave_event"):
            return
        try:
            events.info(describe(event))
        except Exception:  # noqa: BLE001
            pass

    for name in ("button_press_event", "button_release_event",
                 "scroll_event", "key_press_event", "key_release_event",
                 "resize_event", "pick_event", "close_event"):
        canvas.mpl_connect(name, handler)

    def on_xlim(axes):
        now = time.perf_counter()
        if now - _xlim_last[0] < 1.0:
            return
        _xlim_last[0] = now
        left, right = axes.get_xlim()
        events.info("границы X → %.4f–%.4f МГц (ширина %.4f)", left, right, right - left)

    def on_ylim(axes):
        low, high = axes.get_ylim()
        events.info("границы Y → %.2f–%.2f dBFS/Гц", low, high)

    ax.callbacks.connect("xlim_changed", on_xlim)
    ax.callbacks.connect("ylim_changed", on_ylim)
    startup.message("Включено логирование ВСЕХ событий графика (view_iq.events)")


def create_figure(path, iq=None, clipping=None, *, spectrum=None):
    import matplotlib.pyplot as plt

    if spectrum is None:
        freq, psd = calculate_spectrum(iq)
        step_hz = SAMPLE_RATE_HZ / FFT_SIZE
    else:
        freq, psd = spectrum.frequency_mhz, spectrum.power_db
        step_hz = spectrum.step_hz
    startup.begin("Чтение настроек JSON")
    settings = load_settings(VIEWER_SETTINGS_FILE)
    startup.end("Чтение настроек JSON")
    # Накопление по проходам (max-hold): объединяем последние проходы и запоминаем,
    # какой проход держит максимум в каждой точке — для раскраски «дорисованных» кусочков.
    source_pass, pass_count = None, 1
    if spectrum is not None and settings.get("show_persistence"):
        startup.begin("Накопление по проходам (max-hold)")
        try:
            from persistence import read_accumulation
            accumulation = read_accumulation(METADATA_DIRECTORY)
            if accumulation is not None:
                acc_freq, held, source, pass_count = accumulation
                if len(acc_freq) == len(freq) and pass_count > 1:
                    freq, psd, source_pass = acc_freq, held.copy(), source
                    spectrum.power_db = psd
            startup.end("Накопление по проходам (max-hold)",
                        f"проходов {pass_count}" if accumulation else "файл накопления не найден")
        except Exception as exc:  # noqa: BLE001 — накопление не должно мешать открытию
            startup.end("Накопление по проходам (max-hold)", f"пропущено: {exc}")
    startup.begin("Создание окна и осей спектра")
    fig, ax = plt.subplots(figsize=FIGURE_SIZE)
    fig.set_facecolor(BACKGROUND_COLOR)
    ax.set_facecolor(PLOT_BACKGROUND_COLOR)
    if spectrum is not None and getattr(spectrum, 'calibration_warning', None):
        ax.text(0.01, 0.98, 'Без калибровки', transform=ax.transAxes,
                color='#ffb3a7', fontsize=settings['axis_font_size'],
                verticalalignment='top', zorder=10)
    ax.tick_params(colors=TEXT_COLOR, labelsize=settings["axis_font_size"])
    ax.xaxis.label.set_color(TEXT_COLOR)
    ax.yaxis.label.set_color(TEXT_COLOR)
    for spine in ax.spines.values():
        spine.set_color(GRID_COLOR)
    fig.subplots_adjust(left=0.07, right=0.98, top=0.97, bottom=0.48)
    if fig.canvas.manager is not None:
        fig.canvas.manager.set_window_title("bladeRF — просмотр IQ")
    if spectrum is None:
        left_edge = (CENTER_FREQUENCY_HZ - ANALOG_BANDWIDTH_HZ / 2) / 1e6
        right_edge = (CENTER_FREQUENCY_HZ + ANALOG_BANDWIDTH_HZ / 2) / 1e6
        ax.axvspan(freq[0], left_edge, color="gray", alpha=0.15)
        ax.axvspan(right_edge, freq[-1], color="gray", alpha=0.15)
    limits = (freq[0], freq[-1]) if spectrum is None else (
        spectrum.header["start_hz"]/1e6, spectrum.header["stop_hz"]/1e6)
    if settings["display_band"]["enabled"]:
        limits = (settings["display_band"]["from_mhz"],
                  settings["display_band"]["to_mhz"])
    ax.set(xlim=limits, xlabel="Частота, МГц",
           ylabel="dBFS/Гц")
    ax.xaxis.label.set_size(settings["axis_font_size"])
    ax.yaxis.label.set_size(settings["axis_font_size"])
    ax.xaxis.set_label_coords(0.995, 0.025)
    ax.xaxis.label.set_horizontalalignment("right")
    ax.xaxis.label.set_verticalalignment("bottom")
    ax.grid(color=GRID_COLOR, alpha=0.55, linewidth=0.6)
    startup.end("Создание окна и осей спектра")
    startup.begin("Расчет скользящей медианы")
    if spectrum is None or spectrum.blended:
        baseline = noise_methods.running_median(psd, step_hz)
    else:
        baseline = np.empty_like(psd)
        # Preserve each receiver tuning's background at seams. A gain/filter
        # step is not itself a signal and must not distort its neighbours.
        for segment in spectrum.slices:
            baseline[segment] = noise_methods.running_median(psd[segment], step_hz)
    startup.end("Расчет скользящей медианы")
    # Нормализация полки шума — двухпроходная:
    # 1й проход: 30 МГц окно, 10-й перцентиль — устойчив к сигналам шириной до ~27 МГц
    #            (DVB-T 8 МГц, LTE 20 МГц, полосы связи 2–5 МГц).
    # 2й проход: 2 МГц running_median по очищенному спектру → точный фон.
    # Ограничение noise_ref: спектр не опускается ниже полки шума.
    startup.begin("Нормализация полки шума (30 МГц + 2 МГц)")
    psd, _noise_ref, _masked = normalize_noise_floor(psd, step_hz)
    baseline = np.full_like(psd, _noise_ref)
    if spectrum is not None:
        spectrum.power_db = psd
    startup.end("Нормализация полки шума (30 МГц + 2 МГц)",
                f"фон {_noise_ref:.1f} dBFS/Hz; маскировано {_masked:,}")
    # Все параметры детекции берутся из настроек (редактируются в окне «Настройки»).
    def detect_params():
        threshold = float(settings["detection_threshold_db"])
        merge = min(float(settings["merge_above_noise_db"]), threshold)
        settings["merge_above_noise_db"] = merge
        return dict(side_offset_khz=float(settings["peak_side_offset_khz"]),
                    minimum_prominence_db=float(settings["peak_min_prominence_db"]),
                    minimum_above_noise_db=threshold,
                    merge_above_noise_db=merge,
                    minimum_width_khz=max(0.0, float(settings["minimum_signal_width_khz"])),
                    bandwidth_rules=settings["signal_band_rules"])
    params = detect_params()
    fig.spectrum_display = SpectrumDisplay(ax, freq, psd, baseline,
                                           threshold_db=params["minimum_above_noise_db"],
                                           merge_db=params["merge_above_noise_db"])
    median_line = fig.spectrum_display.median_line
    median_line.set_visible(settings["show_median"])
    threshold_line = fig.spectrum_display.threshold_line
    threshold_line.set_visible(settings["show_threshold"])
    merge_line = fig.spectrum_display.merge_line
    merge_line.set_visible(settings["show_merge"])
    # Раскраска «дорисованных» кусочков: цвет кусочка = проход, держащий максимум в точке.
    # Красим ТОЛЬКО сигналы (над полкой шума), а не шум, и рисуем ЕДИНОЙ LineCollection —
    # это быстро при любом числе проходов (сотни проходов раньше давали сотни линий и
    # 20+ секунд на старте). Проход 0 остаётся базовой синей линией.
    from matplotlib.collections import LineCollection
    from matplotlib.colors import to_rgba_array
    PASS_PALETTE = to_rgba_array(PASS_COLORS)
    fig.pass_overlays = []

    _MAX_PASS_SEGMENTS = 6000   # больше → рендер замедляется; при узком зуме всё равно меньше

    def draw_pass_overlays():
        if source_pass is None or pass_count <= 1:
            if getattr(fig, "_pass_collection", None) is not None:
                fig._pass_collection.set_visible(False)
            return
        # Ограничиваемся видимым диапазоном — не строим сегменты за экраном.
        xleft, xright = ax.get_xlim()
        in_view = (freq[:-1] >= xleft) & (freq[1:] <= xright)
        above = psd > baseline + 1.0
        link = above[:-1] & above[1:] & (source_pass[:-1] > 0) & in_view
        idx = np.nonzero(link)[0]
        points = np.column_stack((freq, psd))
        if len(idx) == 0:
            if getattr(fig, "_pass_collection", None) is not None:
                fig._pass_collection.set_visible(False)
            return
        # Прореживание: при очень плотном сигнале берём равномерную выборку.
        if len(idx) > _MAX_PASS_SEGMENTS:
            step = max(1, len(idx) // _MAX_PASS_SEGMENTS)
            idx = idx[::step]
        segments = np.stack((points[idx], points[idx + 1]), axis=1)
        colors = PASS_PALETTE[(source_pass[idx] - 1) % len(PASS_COLORS)]
        col = getattr(fig, "_pass_collection", None)
        if col is None:
            col = LineCollection(segments, colors=colors, linewidths=0.9, zorder=3)
            ax.add_collection(col, autolim=False)
            fig._pass_collection = col
        else:
            col.set_segments(segments)
            col.set_color(colors)
            col.set_visible(True)

    draw_pass_overlays()
    startup.begin("Поиск пиков, проценты мощности и выбор ширины")
    all_peaks = detect_peaks(freq, psd, baseline, **params)
    flags = classify_peaks(all_peaks, freq, psd, baseline, settings["signatures"],
                           template_map(settings["signature_templates"]))
    peaks = [p for p, ok in zip(all_peaks, flags) if ok]        # прошедшие сигнатуру
    unmatched = [p for p, ok in zip(all_peaks, flags) if not ok]  # не прошедшие
    startup.end("Поиск пиков, проценты мощности и выбор ширины",
                f"найдено {len(all_peaks)}; помечено {len(peaks)}, серых {len(unmatched)}")
    if spectrum is not None:
        save_signal_report(spectrum, peaks, settings["signal_bandwidths_khz"])
    startup.begin("Создание маркеров, заливки и подписей")
    from matplotlib.collections import LineCollection
    signal_markers = ax.scatter([p.frequency_mhz for p in peaks], [p.power_db for p in peaks],
               marker="v", s=28, color=PEAK_COLOR, zorder=4)
    signal_vlines = LineCollection(vline_segments(peaks, baseline), colors=PEAK_COLOR,
                                   linewidths=0.6, alpha=0.5, zorder=3)
    ax.add_collection(signal_vlines, autolim=False)
    # _all_peaks хранит весь список для viewport-фильтрации в xlim_changed.
    _all_peaks_ref = [peaks]  # изменяемый контейнер — refresh_signals обновляет [0]
    fig.signal_fills_green = create_signal_fills(ax, freq, psd, baseline, peaks,
                                                 color=PEAK_COLOR, visible=settings["show_signal_fill"])
    fig.signal_fills_grey = create_signal_fills(ax, freq, psd, baseline, unmatched,
                                                color=UNMATCHED_COLOR, visible=settings["show_signal_fill"])
    fig.signal_bands = [*fig.signal_fills_green, *fig.signal_fills_grey]
    peak_labels = PeakLabels(ax, peaks, font_size=settings["peak_label_font_size"],
                              color=PEAK_COLOR, background=BACKGROUND_COLOR,
                              show_parameters=settings["show_parameters"],
                              font_family=settings["font_family"])
    peak_labels.set_visible(settings["show_peak_labels"])
    ax.add_artist(peak_labels)
    startup.end("Создание маркеров, заливки и подписей")
    # Переключатели линий/подписей/заливки перенесены в правую панель настроек.
    control_axes, control_widgets, checkbox_by_key = [], [], {}

    def draw_signature_bands():
        """Полупрозрачная полоса сверху спектра (≈5 дБ) с названием каждого диапазона."""
        from matplotlib.patches import Rectangle
        from matplotlib import patheffects
        for artist in getattr(fig, "signature_bands", []):
            try:
                artist.remove()
            except Exception:  # noqa: BLE001 — удаление полос не должно ронять отрисовку
                pass
        y_bottom, y_top = ax.get_ylim()
        height = min(5.0, max(0.1, y_top - y_bottom))
        artists = []
        for rng in settings["signatures"]:
            color = rng.get("color", "#f4b559")
            rect = Rectangle((rng["from_mhz"], y_top - height),
                             rng["to_mhz"] - rng["from_mhz"], height,
                             facecolor=color, edgecolor="none", alpha=0.35,
                             zorder=1.5, clip_on=True)
            ax.add_patch(rect)
            artists.append(rect)
            name = str(rng.get("name", "")).strip()
            if name:
                label = ax.text(rng["from_mhz"], y_top, " " + name, ha="left", va="top",
                                fontsize=7, color="#eef3f8", fontweight="bold",
                                zorder=4, clip_on=True)
                label.set_path_effects([patheffects.withStroke(linewidth=2.2,
                                                               foreground="#0d141c")])
                artists.append(label)
        fig.signature_bands = artists

    fig.signature_bands = []
    draw_signature_bands()

    def _update_markers_to_xlim(axes_obj=None):
        """Обновить маркеры/линии пиков по текущему видимому диапазону."""
        left, right = sorted(ax.get_xlim())
        all_p = _all_peaks_ref[0]
        visible_p = [p for p in all_p if left <= p.frequency_mhz <= right]
        signal_markers.set_offsets([[p.frequency_mhz, p.power_db] for p in visible_p]
                                   if visible_p else np.empty((0, 2)))
        signal_vlines.set_segments(vline_segments(visible_p, baseline))

    ax.callbacks.connect("xlim_changed", _update_markers_to_xlim)

    def refresh_signals(save=True):
        """Перепоиск + сопоставление сигнатур и обновление панели (онлайн)."""
        found = detect_peaks(freq, psd, baseline, **detect_params())
        ok = classify_peaks(found, freq, psd, baseline, settings["signatures"],
                            template_map(settings["signature_templates"]))
        matched = [p for p, m in zip(found, ok) if m]
        grey = [p for p, m in zip(found, ok) if not m]
        _all_peaks_ref[0] = matched   # обновить для xlim callback
        visible_fill = settings["show_signal_fill"]
        # Маркеры/линии фильтруются по xlim через _update_markers_to_xlim.
        _update_markers_to_xlim()
        for band in fig.signal_bands:
            band.remove()
        fig.signal_fills_green = create_signal_fills(ax, freq, psd, baseline, matched,
                                                     color=PEAK_COLOR, visible=visible_fill)
        fig.signal_fills_grey = create_signal_fills(ax, freq, psd, baseline, grey,
                                                    color=UNMATCHED_COLOR, visible=visible_fill)
        fig.signal_bands = [*fig.signal_fills_green, *fig.signal_fills_grey]
        draw_signature_bands()  # обновить верхние полосы участков (диапазон/цвет)
        peak_labels.peaks = matched
        peak_labels.stale = True
        fig.signal_table.set_peaks(matched)
        fig.spectrum_display.merge_db = settings["merge_above_noise_db"]
        fig.spectrum_display.threshold_db = settings["detection_threshold_db"]
        fig.spectrum_display.update()
        fig.signal_peaks = matched
        if save and spectrum is not None:
            save_signal_report(spectrum, matched, settings["signal_bandwidths_khz"])

    # Ключи, изменение которых требует только переключения видимости — без перепоиска пиков.
    _VISIBILITY_ONLY_KEYS = {
        "show_peak_labels", "show_signal_fill", "show_median",
        "show_threshold", "show_merge", "show_signal_table", "show_persistence",
    }

    def _apply_visibility():
        """Быстрое переключение видимости без перепоиска пиков и без сброса zoom."""
        median_line.set_visible(settings["show_median"])
        threshold_line.set_visible(settings["show_threshold"])
        merge_line.set_visible(settings["show_merge"])
        peak_labels.set_visible(settings["show_peak_labels"])
        for band_art in fig.signal_bands:
            band_art.set_visible(settings["show_signal_fill"])
        fig.signal_table.enabled = bool(settings["show_signal_table"])
        fig.canvas.draw_idle()

    def apply_all(reset_band=False):
        """Онлайн-применение всех настроек: детекция, видимость, шрифты, полоса."""
        from matplotlib.font_manager import FontProperties
        # Шрифты и показываемые параметры.
        try:
            peak_labels.font = FontProperties(size=settings["peak_label_font_size"],
                                              family=settings["font_family"])
            peak_labels.show_parameters = settings["show_parameters"]
            ax.tick_params(labelsize=settings["axis_font_size"])
            ax.xaxis.label.set_size(settings["axis_font_size"])
            ax.yaxis.label.set_size(settings["axis_font_size"])
            for widget in control_widgets:
                for lab in (getattr(widget, "labels", None) or
                            ([widget.label] if hasattr(widget, "label") else [])):
                    lab.set_fontsize(settings["control_font_size"])
                    lab.set_fontfamily(settings["font_family"])
        except Exception as exc:  # noqa: BLE001 — шрифт не должен ронять применение
            startup.message(f"Шрифты: {exc}")
        fig.signal_table.font_size = settings["table_font_size"]
        fig.signal_table.font_family = settings["font_family"]
        fig.signal_table.show_parameters = settings["show_parameters"]
        fig.signal_table.enabled = bool(settings["show_signal_table"])
        # Видимость линий и подписей.
        median_line.set_visible(settings["show_median"])
        threshold_line.set_visible(settings["show_threshold"])
        merge_line.set_visible(settings["show_merge"])
        peak_labels.set_visible(settings["show_peak_labels"])
        # Полоса показа: zoom сбрасываем ТОЛЬКО при явном reset_band или сбросе настроек.
        if reset_band:
            band = settings["display_band"]
            if band["enabled"] and 0 <= band["from_mhz"] < band["to_mhz"]:
                ax.set_xlim(band["from_mhz"], band["to_mhz"])
            elif not band["enabled"]:
                ax.set_xlim(freq[0], freq[-1])
        refresh_signals()  # перепоиск + обновление маркеров/заливки/таблицы/линий
        # Синхронизация галочек с настройками (после «Сброса»).
        for key, widget in checkbox_by_key.items():
            if widget.get_status()[0] != bool(settings[key]):
                widget.eventson = False
                try:
                    widget.set_active(0)
                finally:
                    widget.eventson = True
        fig.canvas.draw_idle()

    def save_settings_keys(keys):
        for key in keys:
            fig.panel_layout.set_setting(key, settings[key])

    def on_settings_change(key, value):
        if key is None:  # Сброс к значениям по умолчанию.
            startup.message("Настройки: СБРОС к значениям по умолчанию")
            from settings_panel import reset_values
            reset_values(settings)
            save_settings_keys([k for k in DEFAULTS
                                if k not in ("signal_bandwidths_khz", "spectrum_height_ratio")])
            apply_all(reset_band=True)
        elif key in _VISIBILITY_ONLY_KEYS:
            # Простые переключатели видимости: не трогаем zoom и не перепоискиваем пики.
            startup.message(f"Настройка изменена: {key} = {value}")
            save_settings_keys([key])
            _apply_visibility()
        else:
            startup.message(f"Настройка изменена: {key} = {value}")
            save_settings_keys([key.split(".")[0]])
            apply_all(reset_band=(key == "display_band"))

    fig.apply_settings = on_settings_change  # онлайн-применение (панель настроек / тесты)

    def coordinates(x, y):
        index = int(np.clip(np.searchsorted(freq, x), 0, len(freq) - 1))
        return f"{x:.6f} МГц | спектр {psd[index]:.2f} dBFS/Гц"

    ax.format_coord = coordinates
    # Matplotlib хранит слабые ссылки: сохраняем элементы управления на весь срок окна.
    fig.iq_controls = tuple(control_widgets)
    fig.signal_peaks = peaks
    fig.sweep_spectrum = spectrum
    startup.begin("Создание таблицы частот")
    fig.signal_table = SignalTable(
        fig, peaks, rows_per_page=SIGNAL_TABLE_VISIBLE_ROWS, font_size=settings["table_font_size"],
        background=BACKGROUND_COLOR, foreground=TEXT_COLOR, border=GRID_COLOR,
        show_parameters=settings["show_parameters"], font_family=settings["font_family"],
        enabled=settings["show_signal_table"], bandwidths_khz=settings["signal_bandwidths_khz"])
    startup.end("Создание таблицы частот")
    fig.peak_labels = peak_labels
    fig.viewer_settings = settings
    startup.begin("Разделитель панелей и навигация мышью")
    fig.panel_layout = PanelLayout(fig, ax, control_axes, fig.signal_table,
                                    VIEWER_SETTINGS_FILE, DEFAULT_SPECTRUM_HEIGHT_RATIO)
    fig.spectrum_navigation = SpectrumNavigation(ax, step_hz / 1e6,
                                                 zoom_factor=ZOOM_FACTOR)

    def select_signal(peak):
        startup.message(f"Выбран сигнал в таблице: {peak.frequency_mhz:.6f} МГц "
                        f"(SNR {peak.snr_db:.1f} дБ, ширина {peak.signal_width_khz} кГц)")
        half_span = max(.05, (peak.signal_width_khz or 25) / 1000 * 5)
        fig.spectrum_navigation._set_limits(peak.frequency_mhz-half_span,
                                             peak.frequency_mhz+half_span)
        fig.spectrum_navigation._remember()

    fig.signal_table.on_select = select_signal
    startup.end("Разделитель панелей и навигация мышью")
    attach_full_event_logging(fig, ax)  # логировать АБСОЛЮТНО все события графика

    # --- Живое обновление: раз в 5 сек подтягиваем свежий accumulation.npz и
    # перерисовываем составной сигнал, НЕ меняя зум/границы осей. Перерисовка только
    # когда файл реально обновился («по мере появления новых данных»).
    # Тяжёлый расчёт (normalize_noise_floor) выполняется в фоновом потоке, чтобы не
    # блокировать UI. Результат применяется к интерфейсу через Tk after(0, ...). ---
    import threading as _threading

    fig._live_computing = False   # флаг: фоновый расчёт уже запущен

    def _apply_live_result(new_psd_arr, noise_ref_val, source_arr, count_val):
        """Применить результат фонового расчёта к UI (вызывается на main-потоке)."""
        nonlocal psd, baseline, source_pass, pass_count
        try:
            xlim, ylim = ax.get_xlim(), ax.get_ylim()
            psd[:] = new_psd_arr
            baseline[:] = noise_ref_val
            source_pass, pass_count = source_arr, int(count_val)
            if spectrum is not None:
                spectrum.power_db = psd
            fig.spectrum_display.power = psd
            fig.spectrum_display.baseline = baseline
            fig.spectrum_display.update()
            draw_pass_overlays()
            refresh_signals(save=False)
            ax.set_xlim(xlim)
            ax.set_ylim(ylim)
            fig.canvas.draw_idle()
            startup.message(f"Живое обновление: проходов {pass_count}, "
                            f"сигналов {len(fig.signal_peaks)}, фон {noise_ref_val:.1f} dBFS/Hz")
        except Exception as exc:  # noqa: BLE001
            startup.message(f"Живое обновление (применение) пропущено: {exc}")
        finally:
            fig._live_computing = False

    def _compute_live(mtime, held, source, count):
        """Тяжёлый расчёт в фоновом потоке."""
        try:
            new_psd_arr, noise_ref_val, _ = normalize_noise_floor(held, step_hz)
            # Запланировать UI-обновление на main-поток через Tk
            tk_widget = getattr(fig.canvas, "get_tk_widget", None)
            if tk_widget is not None:
                fig.canvas.get_tk_widget().after(
                    0, lambda: _apply_live_result(new_psd_arr, noise_ref_val, source, count))
            else:
                _apply_live_result(new_psd_arr, noise_ref_val, source, count)
        except Exception as exc:  # noqa: BLE001
            startup.message(f"Живое обновление (расчёт) пропущено: {exc}")
            fig._live_computing = False

    def live_update(_event=None):
        if fig._live_computing:
            return  # предыдущий расчёт ещё не завершён — пропустить тик
        try:
            npz = METADATA_DIRECTORY / "accumulation.npz"
            if not npz.exists():
                return
            mtime = npz.stat().st_mtime_ns
            if mtime == getattr(fig, "_accumulation_mtime", None):
                return  # данные не менялись
            from persistence import read_accumulation
            accumulation = read_accumulation(METADATA_DIRECTORY)
            if accumulation is None:
                return
            acc_freq, held, source, count = accumulation
            if len(acc_freq) != len(freq):
                return  # другая частотная сетка
            fig._accumulation_mtime = mtime
            fig._live_computing = True
            _threading.Thread(target=_compute_live, args=(mtime, held, source, count),
                              daemon=True).start()
        except Exception as exc:  # noqa: BLE001
            startup.message(f"Живое обновление пропущено: {exc}")

    if spectrum is not None and hasattr(fig.canvas, "new_timer"):
        fig._accumulation_mtime = None
        fig._live_timer = fig.canvas.new_timer(interval=5000)
        fig._live_timer.add_callback(live_update)
        fig._live_timer.start()

    embed_settings_sidebar(fig, settings, on_settings_change)
    return fig


def embed_settings_sidebar(fig, settings, on_change):
    """Встроить панель всех настроек сбоку от графика прямо в главное окно (TkAgg)."""
    if not hasattr(fig.canvas, "get_tk_widget"):
        return False  # Не-Tk backend (например, Agg при --no-gui): панель не нужна.
    try:
        import tkinter as tk
        from settings_panel import SettingsForm
        from signature_editor import SignatureEditor
        canvas_widget = fig.canvas.get_tk_widget()
        container = canvas_widget.master
        sidebar = tk.Frame(container, bg="#0d141c", width=450)
        sidebar.pack_propagate(False)
        canvas_widget.pack_forget()
        sidebar.pack(side="right", fill="y")
        canvas_widget.pack(side="left", fill="both", expand=True)
        fig._settings_form = SettingsForm(sidebar, settings, on_change)
        # Редактор сигнатур — в ту же прокручиваемую область, под полями настроек.
        fig._signature_editor = SignatureEditor(fig._settings_form.body, settings, on_change)
        return True
    except Exception as exc:  # noqa: BLE001 — панель не должна мешать работе графика
        startup.message(f"Встроенная панель настроек недоступна: {exc}")
        return False


def main():
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--file", type=Path, help="Одиночный SC16 Q11 вместо полного прохода")
    parser.add_argument("--directory", type=Path, default=DATA_DIRECTORY, help="Папка IQ полного прохода")
    parser.add_argument("--manifest", type=Path, help="Описание конкретного полного прохода")
    parser.add_argument("--recompute", action="store_true", help="Пересчитать спектры из IQ вместо готовых PSD")
    parser.add_argument("--raw-stitch", action="store_true", help="Склейка без перекрытия (по умолчанию)")
    parser.add_argument("--no-calibration", action="store_true", help="Открыть спектр без калибровки")
    parser.add_argument("--save", type=Path, help="Сохранить график в PNG")
    parser.add_argument("--no-gui", action="store_true", help="Только сохранение, без окна")
    args = parser.parse_args()
    if args.no_gui and args.save is None:
        parser.error("Для --no-gui укажите --save spectrum.png")
    startup.begin("Инициализация Matplotlib и графического backend")
    import matplotlib
    matplotlib.use("Agg" if args.no_gui else "TkAgg")
    import matplotlib.pyplot as plt
    startup.end("Инициализация Matplotlib и графического backend", matplotlib.get_backend())

    try:
        if args.file:
            iq, clipping = read_iq(args.file)
            fig = create_figure(args.file, iq, clipping)
        else:
            startup.begin("Загрузка и склейка полного прохода")
            try:
                spectrum = load_sweep(args.directory, METADATA_DIRECTORY, args.manifest,
                                      args.recompute, startup.message, blend=not args.raw_stitch)
            except (OSError, ValueError) as exc:
                # Полного прохода нет — показываем накопление accumulation.npz, если оно есть.
                from persistence import read_accumulation, synthesize_spectrum
                accumulation = None if args.manifest else read_accumulation(METADATA_DIRECTORY)
                if accumulation is None:
                    raise
                startup.message(f"Нет полного прохода ({exc}); открываю накопление accumulation.npz")
                spectrum = synthesize_spectrum(accumulation, METADATA_DIRECTORY)
            if not args.no_calibration and not spectrum.blended:
                from nf_calibration import apply_matching_calibration
                try:
                    calibration_path = apply_matching_calibration(spectrum)
                    startup.message(f"Применена калибровка 50 Ом: {calibration_path}")
                except ValueError as exc:
                    spectrum.calibration_warning = str(exc)
                    startup.message(f"ВНИМАНИЕ: {exc} Спектр открыт без коррекции.")
            startup.end("Загрузка и склейка полного прохода", f"{len(spectrum.power_db):,} точек")
            fig = create_figure(spectrum.manifest, spectrum=spectrum)
        startup.arm_first_draw(fig, show_summary=not args.no_gui)
        if args.save:
            startup.begin("Сохранение PNG")
            fig.savefig(args.save, dpi=150)
            startup.end("Сохранение PNG", str(args.save))
            print(f"График сохранен: {args.save}")
        if not args.no_gui:
            plt.show()
        else:
            plt.close(fig)
            startup.summary()
    except (OSError, ValueError) as exc:
        startup.message(f"ОШИБКА ЗАПУСКА: {exc}")
        print(f"Ошибка: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
