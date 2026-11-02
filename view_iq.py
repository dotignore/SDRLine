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
startup.begin("Импорт SciPy")
from scipy import signal
startup.end("Импорт SciPy")
startup.begin("Импорт модулей интерфейса и обработки")
import noise_methods
from spectrum_navigation import SpectrumNavigation
from signal_peaks import detect_peaks
from signal_table import SignalTable
from panel_layout import PanelLayout
from peak_labels import PeakLabels
from viewer_config import load_settings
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
SIGNAL_TABLE_VISIBLE_ROWS = 8
DEFAULT_SPECTRUM_HEIGHT_RATIO = 0.20  # Верх 20%, низ 80%; затем читается JSON
VIEWER_SETTINGS_FILE = Path(__file__).resolve().with_name("viewer_settings.json")
PEAK_COLOR = "#83e6b7"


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
    # Усредняем мощность в линейной шкале, затем переводим в дБ.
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


def create_figure(path, iq=None, clipping=None, *, spectrum=None):
    import matplotlib.pyplot as plt
    from matplotlib.widgets import CheckButtons

    if spectrum is None:
        freq, psd = calculate_spectrum(iq)
        step_hz = SAMPLE_RATE_HZ / FFT_SIZE
    else:
        freq, psd = spectrum.frequency_mhz, spectrum.power_db
        step_hz = spectrum.step_hz
    startup.begin("Чтение настроек JSON")
    settings = load_settings(VIEWER_SETTINGS_FILE)
    startup.end("Чтение настроек JSON")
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
    from scipy.ndimage import percentile_filter as _pf
    startup.begin("Нормализация полки шума (30 МГц + 2 МГц)")
    _psd64 = np.asarray(psd, dtype=np.float64)
    _mask_w = max(3, int(round(30_000_000 / step_hz)) | 1)
    _robust_floor = _pf(_psd64, percentile=10, size=_mask_w, mode='nearest')
    _mask_signal = _psd64 > _robust_floor + 6.0
    _idx = np.arange(len(_psd64))
    _good = ~_mask_signal
    _psd_clean = (np.interp(_idx, _idx[_good], _psd64[_good])
                  if _good.sum() > 10 else _robust_floor)
    _norm_baseline = noise_methods.running_median(_psd_clean, step_hz)
    _noise_ref = float(np.median(_norm_baseline))
    psd = (_psd64 - _norm_baseline + _noise_ref).astype(np.float32)
    psd = np.maximum(psd, _noise_ref).astype(np.float32)
    baseline = np.full_like(psd, _noise_ref)
    if spectrum is not None:
        spectrum.power_db = psd
    startup.end("Нормализация полки шума (30 МГц + 2 МГц)",
                f"фон {_noise_ref:.1f} dBFS/Hz; маскировано {_mask_signal.sum():,}")
    fig.spectrum_display = SpectrumDisplay(ax, freq, psd, baseline)
    median_line = fig.spectrum_display.median_line
    median_line.set_visible(settings["show_median"])
    startup.begin("Поиск пиков, проценты мощности и выбор ширины")
    peaks = detect_peaks(freq, psd, baseline, side_offset_khz=PEAK_SIDE_OFFSET_KHZ,
                         minimum_prominence_db=PEAK_MIN_PROMINENCE_DB,
                         minimum_above_noise_db=PEAK_MIN_ABOVE_NOISE_DB,
                         bandwidth_rules=settings["signal_band_rules"])
    startup.end("Поиск пиков, проценты мощности и выбор ширины", f"найдено сигналов: {len(peaks)}")
    if spectrum is not None:
        save_signal_report(spectrum, peaks, settings["signal_bandwidths_khz"])
    startup.begin("Создание маркеров, заливки и подписей")
    ax.scatter([p.frequency_mhz for p in peaks], [p.power_db for p in peaks],
               marker="v", s=28, color=PEAK_COLOR, zorder=4)
    signal_bands = create_signal_fills(ax, freq, psd, baseline, peaks,
                                       color=PEAK_COLOR,
                                       visible=settings["show_signal_fill"])
    peak_labels = PeakLabels(ax, peaks, font_size=settings["peak_label_font_size"],
                              color=PEAK_COLOR, background=BACKGROUND_COLOR,
                              show_parameters=settings["show_parameters"],
                              font_family=settings["font_family"])
    peak_labels.set_visible(settings["show_peak_labels"])
    ax.add_artist(peak_labels)
    startup.end("Создание маркеров, заливки и подписей")
    startup.begin("Создание чекбоксов")
    control_axes, control_widgets = [], []
    definitions = [("Скользящая медиана", "show_median", "#ffac5b"),
                   ("Подписи сигналов", "show_peak_labels", PEAK_COLOR),
                   ("Заливка сигналов", "show_signal_fill", PEAK_COLOR)]
    for label, setting_name, color in definitions:
        checkbox_axes = fig.add_axes((0.07, 0.365, 0.30, 0.045))
        checkbox_axes.set_facecolor(BACKGROUND_COLOR)
        checkbox_axes.set_frame_on(False)
        checkboxes = CheckButtons(checkbox_axes, [label], [settings[setting_name]],
                                  frame_props={"edgecolor": [color],
                                               "facecolor": [PLOT_BACKGROUND_COLOR]},
                                  check_props={"facecolor": [color]})
        checkboxes.labels[0].set_color(color)
        checkboxes.labels[0].set_fontsize(settings["control_font_size"])
        checkboxes.labels[0].set_fontfamily(settings["font_family"])

        def toggle(_, widget=checkboxes, key=setting_name):
            active = widget.get_status()[0]
            if key == "show_median":
                median_line.set_visible(active)
            elif key == "show_peak_labels":
                peak_labels.set_visible(active)
            elif key == "show_signal_fill":
                for band in signal_bands:
                    band.set_visible(active)
            settings[key] = active
            fig.panel_layout.set_setting(key, active)
            fig.canvas.draw_idle()

        checkboxes.on_clicked(toggle)
        control_axes.append(checkbox_axes)
        control_widgets.append(checkboxes)
    startup.end("Создание чекбоксов")

    def coordinates(x, y):
        index = int(np.clip(np.searchsorted(freq, x), 0, len(freq) - 1))
        return f"{x:.6f} МГц | спектр {psd[index]:.2f} dBFS/Гц"

    ax.format_coord = coordinates
    # Matplotlib хранит слабые ссылки: сохраняем элементы управления на весь срок окна.
    fig.iq_controls = tuple(control_widgets)
    fig.signal_peaks = peaks
    fig.sweep_spectrum = spectrum
    fig.signal_bands = signal_bands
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
        half_span = max(.05, (peak.signal_width_khz or 25) / 1000 * 5)
        fig.spectrum_navigation._set_limits(peak.frequency_mhz-half_span,
                                             peak.frequency_mhz+half_span)
        fig.spectrum_navigation._remember()

    fig.signal_table.on_select = select_signal
    startup.end("Разделитель панелей и навигация мышью")
    return fig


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
            spectrum = load_sweep(args.directory, METADATA_DIRECTORY, args.manifest,
                                  args.recompute, startup.message, blend=not args.raw_stitch)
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
