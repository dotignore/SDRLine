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
from signatures import classify_peaks, template_map, range_for, sort_ranges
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
# Выравнивание проходов/линии на общий пол ref0 (align_spectrum_to_floor): вычитаем
# НИЗКО-перцентильную полку (p12, окно 2 МГц) — она СЛЕДУЕТ за широкими подъёмами пола
# (per-pass AGC/десенс), горбами формы тракта и СТЫКАМИ сегментов, выравнивая их, но иммунна
# к узким сигналам (сигналы целы). Полку берём НИЗКИМ перцентилем (p3) = низ шумовой
# дорожки → после вычитания шум сидит ВЫШЕ ref0 (как в реальном SDR), а не симметрично
# вокруг, поэтому сигналы не уходят ниже полки. Снизу — только страховочный кламп.
PCT_FLOOR = 3                  # перцентиль полки: низ шумовой дорожки (следует за полом, не за сигналами)
PCT_WIN_HZ = 1_000_000         # окно перцентиля (> ширины сигналов, но узкое, чтобы ловить плечи-шолдеры стыков ~1-2 МГц)
PCT_SMOOTH_HZ = 200_000        # лёгкое сглаживание полки
FLOOR_CLAMP_SLACK_DB = 0.0     # кламп ровно на полку: ниже полки шума сигнала быть не может (p3=низ дорожки → штатный шум и так выше)
# Доводка швов: в зонах РЧ-перехлёста соседних чанков остаётся плечо-горб полки (~0.5-1 дБ,
# остаток кроссфейда краёв фильтра). Вычитаем ТОЛЬКО избыток полки над интерполяцией чистого
# пола по краям зоны (оценка по НИЗКОМУ перцентилю p5 — узкие сигналы не задирают), сглаженно
# и с тейпером к 0 на краях → пол выравнивается, а сигналы смещаются вместе с полом (не теряются).
SEAM_FLOOR_PCT = 5             # перцентиль оценки полки в зоне перехлёста (между несущими)
SEAM_PAD_HZ = 2_000_000        # поля по обе стороны зоны (якоря «чистого» пола + тейпер)
SEAM_WIN_HZ = 600_000          # окно перцентиля/сглаживания коррекции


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


def normalize_noise_floor(psd, step_hz, segment_edges=None):
    """Двухпроходная нормализация полки шума: 30 МГц/10-й перцентиль, затем 2 МГц
    running_median по очищенному спектру. Возвращает (psd_норм, noise_ref, маскировано).
    Спектр не опускается ниже noise_ref. Вынесено для переиспользования в живом обновлении.

    segment_edges — индексы начал 56-МГц сегментов перестройки. Если заданы, полка
    считается ОТДЕЛЬНО в границах каждого сегмента: иначе окно 30 МГц размазывается
    через стыки и оставляет широкие «горбы» формы тракта у краёв сегментов. Посегментный
    расчёт вбирает эти горбы в фон и выравнивает их (реальные узкие сигналы сохраняются).
    """
    from scipy.ndimage import percentile_filter
    psd64 = np.asarray(psd, dtype=np.float64)
    total = len(psd64)
    if segment_edges is None:
        bounds = [0, total]
    else:
        bounds = sorted(set([0, total] + [int(e) for e in segment_edges if 0 < int(e) < total]))
    norm_baseline = np.empty(total, dtype=np.float64)
    masked = 0
    for lo, hi in zip(bounds[:-1], bounds[1:]):
        seg = psd64[lo:hi]
        if len(seg) < 3:
            norm_baseline[lo:hi] = seg
            continue
        mask_w = max(3, int(round(30_000_000 / step_hz)) | 1)
        mask_w = min(mask_w, len(seg) if len(seg) % 2 else len(seg) - 1)
        robust_floor = percentile_filter(seg, percentile=10, size=mask_w, mode='nearest')
        mask_signal = seg > robust_floor + 6.0
        idx = np.arange(len(seg))
        good = ~mask_signal
        seg_clean = (np.interp(idx, idx[good], seg[good]) if good.sum() > 10 else robust_floor)
        norm_baseline[lo:hi] = noise_methods.running_median(seg_clean, step_hz)
        masked += int(mask_signal.sum())
    noise_ref = float(np.median(norm_baseline))
    out = np.maximum(psd64 - norm_baseline + noise_ref, noise_ref).astype(np.float32)
    return out, noise_ref, masked


def _segment_bounds(total, segment_edges):
    if segment_edges is None:
        return [0, total]
    return sorted(set([0, total] + [int(e) for e in segment_edges if 0 < int(e) < total]))


def segment_coarse_floor(spectrum_db, step_hz, segment_edges=None,
                         window_hz=10_000_000, percentile=10):
    """Грубый фон ПО СЕГМЕНТАМ: низкий перцентиль в широком окне — устойчивый уровень шума
    НИЖЕ сигналов, следует за формой тракта. Дорогой (percentile_filter), поэтому считается
    один раз (по среднему) и переиспользуется как порог отсечки сигналов для всех проходов."""
    from scipy.ndimage import percentile_filter
    data = np.asarray(spectrum_db, dtype=np.float64)
    total = len(data)
    out = np.empty(total, dtype=np.float64)
    for lo, hi in zip(_segment_bounds(total, segment_edges)[:-1], _segment_bounds(total, segment_edges)[1:]):
        seg = data[lo:hi]
        if len(seg) < 3:
            out[lo:hi] = seg
            continue
        cw = max(3, int(round(window_hz / step_hz)) | 1)
        cw = min(cw, len(seg) if len(seg) % 2 else len(seg) - 1)
        out[lo:hi] = percentile_filter(seg, percentile=percentile, size=cw, mode='nearest')
    return out


def segment_floor_baseline(spectrum_db, step_hz, segment_edges=None, coarse=None,
                           clip_db=15.0, smooth_hz=2_000_000):
    """Гладкая полка шума ПО СЕГМЕНТАМ для ОДНОГО прохода: следует за его собственным уровнем
    шума и широкими «горбами» формы тракта, игнорируя узкие сигналы.

    Как: отсекаем всё выше (coarse+clip_db) — сильные узкие сигналы срезаются, форма тракта
    ≤clip_db сохраняется — затем усредняем box-фильтром (uniform_filter1d, O(n), быстро на
    сетке 1 кГц). Box СЛЕДУЕТ за горбом (окно уже горба), поэтому горб снимается до ~0 дБ.
    coarse (общий грубый фон из segment_coarse_floor) передаём готовым — дорогой перцентиль
    не пересчитывается на каждый проход.

    Для слоёв: layer = проход − baseline + ref0. Полка КАЖДОГО прохода ложится на один и тот
    же ровный уровень ref0 — единая линия шума, — а узкие сигналы остаются выбросами."""
    from scipy.ndimage import uniform_filter1d
    data = np.asarray(spectrum_db, dtype=np.float64)
    total = len(data)
    if coarse is None:
        coarse = segment_coarse_floor(data, step_hz, segment_edges)
    clipped = np.minimum(data, np.asarray(coarse, dtype=np.float64) + clip_db)
    base = np.empty(total, dtype=np.float64)
    win = max(1, int(round(smooth_hz / step_hz)))
    bounds = _segment_bounds(total, segment_edges)
    for lo, hi in zip(bounds[:-1], bounds[1:]):
        seg = clipped[lo:hi]
        if len(seg) < 3:
            base[lo:hi] = seg
            continue
        base[lo:hi] = uniform_filter1d(seg, size=min(win, len(seg)), mode='nearest')
    return base


def align_spectrum_to_floor(spectrum_db, step_hz, segment_edges, ref0):
    """Выровнять спектр на общий уровень полки шума ref0, сохранив сигналы. По сегментам:

    1) вычесть НИЗКО-перцентильную полку (PCT_FLOOR, окно PCT_WIN_HZ). Низкий перцентиль в
       окне шире сигналов, но уже горбов, СЛЕДУЕТ за широкими подъёмами пола (per-pass
       AGC/десенс — напр. поднятая полка 76–95 у части проходов), за горбами формы тракта и
       за уровнями по разные стороны СТЫКОВ сегментов → всё это выравнивается; узкие сигналы
       перцентиль не задирают → сигналы (в т.ч. слабые) сохраняются;
    2) НЕ центрируем: p3 — это НИЗ дорожки шума, поэтому после вычитания шум сидит ВЫШЕ ref0
       (как в реальном SDR), сигналы ещё выше, и ничего штатно не уходит ниже полки;
    3) кламп снизу на полку (ref0 - FLOOR_CLAMP_SLACK_DB, по умолчанию 0): ниже полки шума
       сигнала быть не может, поэтому провалы-артефакты на КРАЯХ сильных блоков (база поднята
       внутри блока, у края реальный уровень падает → провал) прижимаются ровно к полке и
       сливаются с линией пола. Штатный шум это не трогает (p3 → шум и так выше ref0).

    Возвращает выровненный спектр float32 (это то, что рисуется; детекция — на исходном psd)."""
    from scipy.ndimage import percentile_filter, uniform_filter1d
    data = np.asarray(spectrum_db, dtype=np.float64)
    total = len(data)
    bounds = _segment_bounds(total, segment_edges)
    w = max(3, int(round(PCT_WIN_HZ / step_hz)) | 1)
    sm = max(1, int(round(PCT_SMOOTH_HZ / step_hz)))
    out = np.empty(total, dtype=np.float64)
    for lo, hi in zip(bounds[:-1], bounds[1:]):
        seg = data[lo:hi]
        if len(seg) < 3:
            out[lo:hi] = ref0
            continue
        ww = min(w, len(seg) if len(seg) % 2 else len(seg) - 1)
        base = percentile_filter(seg, PCT_FLOOR, size=ww, mode='nearest')
        base = uniform_filter1d(base, size=min(sm, len(seg)), mode='nearest')
        out[lo:hi] = seg - base + ref0   # без центрирования: p3 = низ дорожки → шум выше ref0
    np.maximum(out, ref0 - FLOOR_CLAMP_SLACK_DB, out=out)
    return out.astype(np.float32)


def flatten_seam_overlaps(layer, overlap_ranges, step_hz, ref0):
    """Доводка швов: в каждой зоне РЧ-перехлёста [b0,b1] вычесть сглаженный избыток полки
    над интерполяцией чистого пола по краям. Избыток берётся по НИЗКОМУ перцентилю (p5),
    поэтому узкие сигналы его не задирают; коррекция вычитается из ВСЕХ точек зоны (пол и сигналы
    смещаются вместе → сигналы не теряются, их SNR над полом сохраняется). Тейпер к 0 на краях
    зоны не даёт создать новые ступеньки. Возвращает float32."""
    if not overlap_ranges:
        return np.asarray(layer, dtype=np.float32)
    from scipy.ndimage import percentile_filter, uniform_filter1d
    out = np.asarray(layer, dtype=np.float64).copy()
    n_total = len(out)
    pad = max(1, int(round(SEAM_PAD_HZ / step_hz)))
    win = max(3, int(round(SEAM_WIN_HZ / step_hz)) | 1)
    sm = max(1, int(round(SEAM_WIN_HZ / step_hz)))
    ramp = 0.5 * (1.0 - np.cos(np.pi * np.arange(pad) / pad))   # raised-cosine тейпер
    for b0, b1 in overlap_ranges:
        a = max(0, b0 - pad)
        z = min(n_total, b1 + pad)
        seg = out[a:z]
        n = len(seg)
        if n < 2 * pad + 5:
            continue
        ww = min(win, n if n % 2 else n - 1)
        lf = percentile_filter(seg, SEAM_FLOOR_PCT, size=ww, mode='nearest')
        left = np.median(lf[:pad])
        right = np.median(lf[-pad:])
        target = np.linspace(left, right, n)          # «чистый» пол по краям зоны
        excess = uniform_filter1d(np.maximum(lf - target, 0.0),
                                  size=min(sm, n), mode='nearest')
        taper = np.ones(n)
        taper[:pad] = ramp
        taper[-pad:] = ramp[::-1]
        seg -= excess * taper
    np.maximum(out, ref0, out=out)
    return out.astype(np.float32)


def remove_narrow_spikes(line, step_hz, max_width_khz, min_prom_db):
    """Погасить УЗКИЕ спуры-иголки (внутренние birdie приёмника: гармоники тактов/USB,
    остаточные DC/LO). Спур — пик ШИРИНОЙ <= max_width_khz, торчащий выше локальной медианы
    на > min_prom_db. Такие заменяем локальной медианой (гаснут), а более ШИРОКИЕ пики
    (реальные сигналы) не трогаем. IQ-коррекция (в C-захвате) birdie не убирает — это не
    зеркала; здесь чистим их на уровне отображения. Возвращает float32.

    Детекция (detect_peaks, курсор, spectrum.power_db) работает на исходном psd — не искажаем."""
    from scipy.ndimage import median_filter
    data = np.asarray(line, dtype=np.float64)
    khz = step_hz / 1000.0
    if max_width_khz <= 0 or min_prom_db <= 0 or khz <= 0:
        return data.astype(np.float32)
    max_w = max(1, int(round(max_width_khz / khz)))         # макс. ширина спура в бинах
    win = max(3, (int(round(max_width_khz * 3 / khz)) | 1))  # окно медианы (шире спура)
    med = median_filter(data, size=min(win, len(data)), mode='nearest')
    out = data.copy()
    idx = np.flatnonzero((data - med) > min_prom_db)
    if idx.size:
        for run in np.split(idx, np.flatnonzero(np.diff(idx) > 1) + 1):
            if len(run) <= max_w:                            # узкий пик — гасим до медианы
                out[run] = med[run]
    return out.astype(np.float32)


def suppress_iq_images(line, freq, seg_centers_mhz, min_rejection_db, source_min_db,
                       tol_khz, half_width_mhz=28.0):
    """Погасить IQ-ЗЕРКАЛА (образы реальных сигналов из-за IQ-дисбаланса приёмника).

    Образ сигнала на частоте f из сегмента с центром гетеродина f_c лежит на 2*f_c - f и ВСЕГДА
    СЛАБЕЕ оригинала (подавление зеркала у приёмника обычно 20-50 дБ). Ищем сильные пики-источники;
    для каждого считаем зеркальную частоту по центрам сегментов; если там есть пик, который слабее
    источника не меньше чем на min_rejection_db (т.е. это тусклая копия, а не самостоятельный
    сигнал) — прижимаем его к локальному полу. Реальные сигналы (сравнимой силы) не трогаем.

    Только отображение; детекция/курсор работают на исходном psd. Возвращает float32."""
    data = np.asarray(line, dtype=np.float64)
    n = len(data)
    if n < 8 or not len(seg_centers_mhz) or min_rejection_db <= 0 or tol_khz <= 0:
        return data.astype(np.float32)
    khz = (float(freq[1]) - float(freq[0])) * 1000.0
    if khz <= 0:
        return data.astype(np.float32)
    tol = max(1, int(round(tol_khz / khz)))
    from scipy.ndimage import median_filter, maximum_filter
    win = min(81, n if n % 2 else n - 1)
    med = median_filter(data, size=max(3, win), mode='nearest')
    local_max = data == maximum_filter(data, size=2 * tol + 1, mode='nearest')
    sources = np.flatnonzero(local_max & ((data - med) > source_min_db))
    centers = np.sort(np.asarray(seg_centers_mhz, dtype=float))
    f0, f1 = float(freq[0]), float(freq[-1])
    out = data.copy()
    for i in sources:
        f = float(freq[i])
        source_level = data[i]
        for fc in centers:
            if abs(f - fc) > half_width_mhz:        # источник не в этом сегменте
                continue
            f_img = 2.0 * fc - f
            if f_img <= f0 or f_img >= f1:
                continue
            j = int(np.searchsorted(freq, f_img))
            a = max(0, j - tol)
            b = min(n, j + tol + 1)
            k = a + int(np.argmax(data[a:b]))
            image_level = data[k]
            # образ должен ТОРЧАТЬ над полом (это пик) и быть СЛАБЕЕ источника на min_rejection_db
            if (image_level - med[k]) > 2.0 and (source_level - image_level) >= min_rejection_db:
                lo = max(0, k - tol)
                hi = min(n - 1, k + tol)
                aa = max(lo - 1, 0)
                bb = min(hi + 1, n - 1)
                out[lo:hi + 1] = np.interp(freq[lo:hi + 1], (freq[aa], freq[bb]),
                                           (med[aa], med[bb]))
    return out.astype(np.float32)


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
    ax.set(xlim=limits, xlabel="", ylabel="dBFS/Гц")
    ax.xaxis.label.set_size(settings["axis_font_size"])
    ax.yaxis.label.set_size(settings["axis_font_size"])
    # Штатное размещение подписи «Частота, МГц» — по центру под делениями оси, в зазоре
    # label_gap (32px), который PanelLayout оставляет под графиком. Раньше её принудительно
    # ставили внутрь области (set_label_coords 0.995/0.025) → она наезжала на спектр.
    ax.xaxis.labelpad = 2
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
    # Границы 56-МГц сегментов перестройки (индексы начал) — для посегментной полки,
    # чтобы выровнять «горбы» формы тракта у краёв сегментов, а не считать их сигналом.
    def _segment_edge_bins():
        starts = None
        if spectrum is not None and getattr(spectrum, "segments", None):
            starts = [s["start_hz"] / 1e6 for s in spectrum.segments]
        elif spectrum is not None and getattr(spectrum, "segment_starts_mhz", None) is not None:
            starts = list(spectrum.segment_starts_mhz)
        if not starts:
            return None
        return [int(np.searchsorted(freq, b)) for b in starts]
    segment_edges = _segment_edge_bins()

    def _segment_centers_mhz():
        """Центры гетеродина сегментов (МГц) — вокруг них лежат IQ-зеркала (2*fc - f)."""
        segs = getattr(spectrum, "segments", None) if spectrum is not None else None
        if segs:
            out = []
            for s in segs:
                if s.get("center_hz") is not None:
                    out.append(float(s["center_hz"]) / 1e6)
                else:
                    out.append((float(s["start_hz"]) + float(s["stop_hz"])) / 2e6)
            return out
        starts = getattr(spectrum, "segment_starts_mhz", None) if spectrum is not None else None
        if starts is not None and len(starts):
            return [float(s) + 28.0 for s in starts]   # центр = старт + ширина/2 (56/2)
        return []
    segment_centers = _segment_centers_mhz()

    def _overlap_ranges():
        """Зоны РЧ-перехлёста соседних чанков в бинах [b0,b1] — для доводки швов.
        Из точных start/stop (spectrum.segments) либо из начал + эвристика ширины (шаг+8 МГц)."""
        spans = None
        segs = getattr(spectrum, "segments", None) if spectrum is not None else None
        if segs:
            spans = sorted((s["start_hz"] / 1e6, s["stop_hz"] / 1e6) for s in segs)
        else:
            starts = getattr(spectrum, "segment_starts_mhz", None) if spectrum is not None else None
            if starts is not None and len(starts):
                starts = sorted(float(s) for s in starts)
                step = (starts[1] - starts[0]) if len(starts) > 1 else 0.0
                spans = [(s, s + step + 8.0) for s in starts]
        if not spans:
            return []
        ranges = []
        for (s0, e0), (s1, e1) in zip(spans[:-1], spans[1:]):
            if e0 > s1:                            # перехлёст [s1, e0]
                b0 = int(np.searchsorted(freq, s1))
                b1 = int(np.searchsorted(freq, e0))
                if b1 > b0:
                    ranges.append((b0, b1))
        return ranges
    overlap_ranges = _overlap_ranges()
    startup.begin("Нормализация полки шума (30 МГц + 2 МГц)")
    raw_psd = np.array(psd, dtype=np.float32)  # исходный held для рисования линии (шум ниже полки)
    psd, _noise_ref, _masked = normalize_noise_floor(psd, step_hz, segment_edges)
    baseline = np.full_like(psd, _noise_ref)
    if spectrum is not None:
        spectrum.power_db = psd
    startup.end("Нормализация полки шума (30 МГц + 2 МГц)",
                f"фон {_noise_ref:.1f} dBFS/Hz; маскировано {_masked:,}")
    # Блэнкинг спуров: на частотах собственных спуров приёмника (из калибровки 50 Ом)
    # сглаживаем линию спектра до фона — иголки исчезают не только с маркеров, но и с
    # самой линии (как в SDR++). Применяется и при первой отрисовке, и в живом
    # обновлении (иначе max-hold вернул бы спайки).
    def apply_spur_blanking(target_psd):
        spur = getattr(spectrum, "spur_mhz", None) if spectrum is not None else None
        if spur is None or not len(spur) or not settings["spur_mask_enabled"]:
            return 0
        tol = max(0.0, float(settings["spur_mask_tolerance_khz"])) / 1000.0
        if tol <= 0:
            return 0
        spurs = np.sort(np.asarray(spur, dtype=float))
        count = len(freq)
        blanked = 0
        for s in spurs:
            lo = int(np.searchsorted(freq, s - tol, "left"))
            hi = int(np.searchsorted(freq, s + tol, "right")) - 1
            if hi < lo:
                continue
            a = max(lo - 1, 0)
            b = min(hi + 1, count - 1)
            if b <= a:
                continue
            target_psd[lo:hi + 1] = np.interp(freq[lo:hi + 1], (freq[a], freq[b]),
                                              (target_psd[a], target_psd[b]))
            blanked += 1
        return blanked

    def apply_blank_ranges(target_psd):
        """Ручное глушение «плохих» полос (exclude-range как в SDR#): в каждой паре [lo,hi] из
        настройки blank_ranges_mhz прижимаем линию к полу — линейная интерполяция между краями
        полосы. Для известных внутренних артефактов у края развёртки (напр. 995-1000 МГц), которые
        каталог спуров ловит плохо. Детекция/курсор работают на исходном psd — не искажаем."""
        ranges = settings.get("blank_ranges_mhz") or []
        if not ranges:
            return 0
        count = len(freq)
        done = 0
        for pair in ranges:
            try:
                r0, r1 = float(pair[0]), float(pair[1])
            except (TypeError, ValueError, IndexError):
                continue
            lo = int(np.searchsorted(freq, r0, "left"))
            hi = int(np.searchsorted(freq, r1, "right")) - 1
            if hi < lo:
                continue
            a = max(lo - 1, 0)
            b = min(hi + 1, count - 1)
            if b <= a:
                continue
            target_psd[lo:hi + 1] = np.interp(freq[lo:hi + 1], (freq[a], freq[b]),
                                              (target_psd[a], target_psd[b]))
            done += 1
        return done

    _blanked = apply_spur_blanking(psd)
    if _blanked:
        if spectrum is not None:
            spectrum.power_db = psd
        startup.message(f"Блэнкинг спуров: сглажено {_blanked} участков")
    # Все параметры детекции берутся из настроек (редактируются в окне «Настройки»).
    def detect_params():
        threshold = float(settings["detection_threshold_db"])
        merge = min(float(settings["merge_above_noise_db"]), threshold)
        settings["merge_above_noise_db"] = merge
        spur_mhz = getattr(spectrum, "spur_mhz", None) if spectrum is not None else None
        if not settings["spur_mask_enabled"]:
            spur_mhz = None
        return dict(side_offset_khz=float(settings["peak_side_offset_khz"]),
                    minimum_prominence_db=float(settings["peak_min_prominence_db"]),
                    minimum_above_noise_db=threshold,
                    merge_above_noise_db=merge,
                    minimum_width_khz=max(0.0, float(settings["minimum_signal_width_khz"])),
                    bandwidth_rules=settings["signal_band_rules"],
                    spur_mhz=spur_mhz,
                    spur_tolerance_khz=float(settings["spur_mask_tolerance_khz"]))
    params = detect_params()

    def _flatten_line_for_display(arr, ref0):
        """Выровнять ОТОБРАЖАЕМУЮ усреднённую линию тем же align_spectrum_to_floor, что и
        проходы: низко-перцентильная полка выравнивает поднятый пол/горбы/стыки, шум центрируется
        симметрично на полке, сигналы целы, провалы-артефакты срезаются.

        Принимает ИСХОДНЫЙ (ненормализованный) спектр — иначе клампованный psd не даёт шуму
        уйти ниже пола. ВАЖНО: только для рисования линии; детекция (detect_peaks), значения по
        курсору и spectrum.power_db работают на нормализованном psd — реальные dBFS/Гц целы."""
        line = align_spectrum_to_floor(arr, step_hz, segment_edges, ref0)
        line = flatten_seam_overlaps(line, overlap_ranges, step_hz, ref0)
        if settings.get("narrow_spike_removal", True):
            line = remove_narrow_spikes(line, step_hz,
                                        float(settings.get("narrow_spike_max_width_khz", 6.0)),
                                        float(settings.get("narrow_spike_min_prom_db", 6.0)))
        apply_spur_blanking(line)
        apply_blank_ranges(line)
        if settings.get("iq_image_removal", False):
            line = suppress_iq_images(line, freq, segment_centers,
                                      float(settings.get("iq_image_min_rejection_db", 20.0)),
                                      float(settings.get("iq_image_source_min_db", 12.0)),
                                      float(settings.get("iq_image_tolerance_khz", 5.0)))
        return line

    # Линию рисуем из ИСХОДНОГО held (raw_psd), а не из клампованного psd — чтобы шум был виден
    # и ниже полки. Детекция ниже по коду работает на нормализованном psd.
    psd_display = _flatten_line_for_display(raw_psd, _noise_ref)
    fig.spectrum_display = SpectrumDisplay(ax, freq, psd_display, baseline,
                                           threshold_db=params["minimum_above_noise_db"],
                                           merge_db=params["merge_above_noise_db"])
    median_line = fig.spectrum_display.median_line
    median_line.set_visible(settings["show_median"])
    threshold_line = fig.spectrum_display.threshold_line
    threshold_line.set_visible(settings["show_threshold"])
    merge_line = fig.spectrum_display.merge_line
    merge_line.set_visible(settings["show_merge"])
    # Отдельные слои проходов: каждый полный проход (17 сегментов 70–1000 МГц) рисуется
    # своей тонкой полупрозрачной линией своего цвета — видно, как «гуляют» диапазоны от
    # прохода к проходу. Результирующий УСРЕДНЁННЫЙ слой (held_db из accumulation.npz)
    # остаётся основной синей линией поверх них. Каждый проход нормализуется той же полкой
    # шума, что и основная линия, чтобы слои совпадали по уровню.
    from matplotlib.collections import LineCollection

    def _short_pass_label(label, index):
        """Короткая подпись слоя: номер и время из префикса sweep_ГГГГММДД_ЧЧММСС_…"""
        import re as _re
        m = _re.match(r"sweep_\d{8}_(\d{2})(\d{2})(\d{2})", str(label))
        return f"{index + 1}: {m.group(1)}:{m.group(2)}:{m.group(3)}" if m else f"{index + 1}"

    def _load_pass_layers():
        """(labels, выровненные спектры проходов [K,M]) или None. Чистая функция:
        читает файл и общие freq/настройки (только чтение) — безопасна в фоновом потоке.

        Выравнивание: вычитаем из каждого прохода ОДНУ гладкую полку, посчитанную по
        сегментам из среднего по проходам (segment_floor_baseline). Она следует за широкими
        «горбами» формы тракта и за уровнем шума, а считается отдельно в каждом сегменте —
        поэтому и горбы (напр. ~85 МГц), и ступеньки на стыках чанков (напр. ~126 МГц)
        убираются, полки всех проходов ложатся на общий уровень, а узкие спайки сохраняются.
        (Раньше нормализовали каждый проход по отдельности с clamp — это давало плоские
        горизонтальные линии и разброс полок; теперь без clamp и с общей полкой.)
        """
        try:
            from persistence import read_pass_layers
            data = read_pass_layers(METADATA_DIRECTORY)
        except Exception:  # noqa: BLE001
            return None
        if data is None:
            return None
        pass_freq, raw, labels = data
        if (len(pass_freq) != len(freq) or raw.ndim != 2
                or raw.shape[1] != len(freq) or raw.shape[0] == 0):
            return None
        # Полку слоёв привязываем к фону ОСНОВНОЙ линии (baseline).
        ref0 = float(baseline[0]) if np.size(baseline) else float(np.median(raw.mean(axis=0)))
        norm = np.empty_like(raw, dtype=np.float32)
        for i in range(raw.shape[0]):
            # Каждый проход выравниваем на ref0: низко-перцентильная полка следует за поднятым
            # полом/горбами/стыками (выравнивает их), шум центрируется симметрично, провалы-
            # артефакты срезаются. Сигналы (в т.ч. слабые непрерывные) целы.
            layer = align_spectrum_to_floor(raw[i], step_hz, segment_edges, ref0)
            layer = flatten_seam_overlaps(layer, overlap_ranges, step_hz, ref0)
            if settings.get("narrow_spike_removal", True):
                layer = remove_narrow_spikes(layer, step_hz,
                                             float(settings.get("narrow_spike_max_width_khz", 6.0)),
                                             float(settings.get("narrow_spike_min_prom_db", 6.0)))
            apply_spur_blanking(layer)  # те же каталогизированные спуры сглаживаем и на слоях
            apply_blank_ranges(layer)   # и ручные полосы глушения (blank_ranges_mhz)
            if settings.get("iq_image_removal", False):
                layer = suppress_iq_images(layer, freq, segment_centers,
                                           float(settings.get("iq_image_min_rejection_db", 20.0)),
                                           float(settings.get("iq_image_source_min_db", 12.0)),
                                           float(settings.get("iq_image_tolerance_khz", 5.0)))
            norm[i] = layer
        return labels, norm

    fig._pass_layers = None            # (labels, norm[K,M]) — последние загруженные проходы
    fig._pass_layer_collection = None
    fig._pass_legend = None
    _PASS_VIEW_BUCKETS = 1600          # столбиков min/max на весь видимый диапазон

    def _pass_view_segments(norm):
        """Сегменты слоёв, прореженные min/max по ТЕКУЩЕМУ виду — иначе 930k точек на
        десятки проходов дают десятки секунд на кадр. Берём видимый диапазон и сжимаем
        каждый проход до ~_PASS_VIEW_BUCKETS «столбиков» min/max: огибающая сохраняет
        спайки, а точек на два порядка меньше (быстрый рендер при любом зуме)."""
        K, M = norm.shape
        left, right = sorted(ax.get_xlim())
        i0 = max(0, int(np.searchsorted(freq, left)) - 1)
        i1 = min(M, int(np.searchsorted(freq, right)) + 1)
        if i1 - i0 < 2:
            i0, i1 = 0, M
        span = i1 - i0
        buckets = max(1, min(_PASS_VIEW_BUCKETS, span // 2))
        width = span // buckets
        if width < 2:  # точек в виде уже мало — рисуем как есть
            xs = freq[i0:i1]
            return [np.column_stack((xs, norm[k, i0:i1])) for k in range(K)]
        used = width * buckets
        xc = np.repeat(freq[i0:i0 + used].reshape(buckets, width)[:, 0], 2)
        segs = []
        for k in range(K):
            yb = norm[k, i0:i0 + used].reshape(buckets, width)
            yp = np.empty(buckets * 2, dtype=np.float32)
            yp[0::2] = yb.min(axis=1)
            yp[1::2] = yb.max(axis=1)
            segs.append(np.column_stack((xc, yp)))
        return segs

    def _update_pass_legend(labels, colors):
        """Компактная легенда «цвет → проход». При большом числе проходов не строим —
        цвета всё равно повторяются по палитре, а легенда загромождала бы график."""
        old = fig._pass_legend
        if old is not None:
            try:
                old.remove()
            except Exception:  # noqa: BLE001
                pass
            fig._pass_legend = None
        if not bool(settings.get("show_pass_layers", True)) or not labels or len(labels) > 16:
            return
        from matplotlib.lines import Line2D
        handles = [Line2D([0], [0], color=colors[i], lw=2) for i in range(len(labels))]
        texts = [_short_pass_label(lbl, i) for i, lbl in enumerate(labels)]
        leg = ax.legend(handles, texts, loc="upper right", fontsize=6,
                        framealpha=0.25, facecolor=BACKGROUND_COLOR, edgecolor=GRID_COLOR,
                        labelcolor=TEXT_COLOR, title="Проходы", title_fontsize=6)
        if leg is not None and leg.get_title() is not None:
            leg.get_title().set_color(TEXT_COLOR)
        fig._pass_legend = leg

    def draw_pass_layers():
        """Создать/обновить цветные слои проходов и управлять их видимостью."""
        want = bool(settings.get("show_pass_layers", True))
        data = fig._pass_layers
        col = fig._pass_layer_collection
        if not want or data is None:
            if col is not None:
                col.set_visible(False)
            _update_pass_legend([], [])
            return
        labels, norm = data
        segments = _pass_view_segments(norm)
        colors = [PASS_COLORS[i % len(PASS_COLORS)] for i in range(norm.shape[0])]
        if col is None:
            col = LineCollection(segments, colors=colors, linewidths=0.7, alpha=0.5,
                                 zorder=1.8, antialiaseds=False)
            ax.add_collection(col, autolim=False)
            fig._pass_layer_collection = col
        else:
            col.set_segments(segments)
            col.set_color(colors)
        col.set_visible(True)
        _update_pass_legend(labels, colors)

    fig._pass_layers = _load_pass_layers()
    draw_pass_layers()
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
    _ordered_ranges = sort_ranges(settings["signatures"])
    _fill_peaks = [p for p in peaks if range_for(p.frequency_mhz, _ordered_ranges) is not None]
    fig.signal_fills_green = create_signal_fills(ax, freq, psd, baseline, _fill_peaks,
                                                 color=PEAK_COLOR, visible=settings["show_signal_fill"])
    fig.signal_fills_grey = []
    fig.signal_bands = [*fig.signal_fills_green]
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

    def _segment_spans_mhz():
        """Список (начало, конец) каждого чанка в МГц, по возрастанию начала.
        Из spectrum.segments (точные start/stop) либо из segment_starts_mhz (конец
        оцениваем как шаг + типичное РЧ-перекрытие 8 МГц)."""
        segs = getattr(spectrum, "segments", None) if spectrum is not None else None
        if segs:
            spans = sorted((s["start_hz"] / 1e6, s["stop_hz"] / 1e6) for s in segs)
            return spans
        starts = getattr(spectrum, "segment_starts_mhz", None) if spectrum is not None else None
        if starts is not None and len(starts):
            starts = sorted(float(s) for s in starts)
            step = (starts[1] - starts[0]) if len(starts) > 1 else (float(freq[-1]) - starts[0])
            width = step + 8.0  # эвристика перекрытия, если точных концов нет
            return [(s, min(s + width, float(freq[-1]))) for s in starts]
        return None

    def draw_segment_chunks():
        """Полоса чанков под оранжевой линией полки (над подписями частот): границы и
        НОМЕРА сегментов перестройки, зоны РЧ-перекрытия — лёгкая редкая штриховка."""
        from matplotlib.patches import Rectangle
        for artist in getattr(fig, "segment_chunk_artists", []):
            try:
                artist.remove()
            except Exception:  # noqa: BLE001
                pass
        fig.segment_chunk_artists = []
        if not bool(settings.get("show_segment_chunks", True)):
            return
        spans = _segment_spans_mhz()
        if not spans:
            return
        trans = ax.get_xaxis_transform()          # x — данные (МГц), y — доля высоты осей
        top = 0.060                               # верх полосы (ниже оранжевой линии ref0)
        left, right = sorted(ax.get_xlim())
        artists = []
        # Зоны перекрытия соседних чанков — редкая светлая штриховка.
        for (s0, e0), (s1, e1) in zip(spans[:-1], spans[1:]):
            if e0 > s1:                           # есть перекрытие [s1, e0]
                r = Rectangle((s1, 0.0), e0 - s1, top, transform=trans,
                              facecolor="none", edgecolor="#8fd0ff", hatch="////",
                              lw=0.0, alpha=0.35, zorder=4.0, clip_on=True)
                ax.add_patch(r)
                artists.append(r)
        # Границы и номера чанков. Номер — по центру ВИДИМОЙ части чанка, чтобы был виден и
        # при зуме внутрь сегмента (иначе центр всего чанка уходит за кадр).
        for i, (s, e) in enumerate(spans):
            ln, = ax.plot([s, s], [0.0, top], transform=trans, color="#5a7190",
                          lw=0.8, zorder=5.0, clip_on=True)
            artists.append(ln)
            vis_lo, vis_hi = max(s, left), min(e, right)
            if vis_hi > vis_lo:
                t = ax.text((vis_lo + vis_hi) / 2.0, top / 2.0, str(i + 1), transform=trans,
                            ha="center", va="center", fontsize=7, color="#aebfd2",
                            zorder=6.0, clip_on=True)
                artists.append(t)
        last = spans[-1][1]                        # закрывающая граница справа
        ln, = ax.plot([last, last], [0.0, top], transform=trans, color="#5a7190",
                      lw=0.8, zorder=5.0, clip_on=True)
        artists.append(ln)
        fig.segment_chunk_artists = artists

    fig.segment_chunk_artists = []
    draw_segment_chunks()
    ax.callbacks.connect('xlim_changed', lambda _ax: draw_segment_chunks())

    def _update_markers_to_xlim(axes_obj=None):
        """Обновить маркеры/линии пиков по текущему видимому диапазону."""
        left, right = sorted(ax.get_xlim())
        all_p = _all_peaks_ref[0]
        visible_p = [p for p in all_p if left <= p.frequency_mhz <= right]
        signal_markers.set_offsets([[p.frequency_mhz, p.power_db] for p in visible_p]
                                   if visible_p else np.empty((0, 2)))
        signal_vlines.set_segments(vline_segments(visible_p, baseline))

    ax.callbacks.connect("xlim_changed", _update_markers_to_xlim)

    # Слои проходов прорежены под текущий вид — при зуме/пане пересобираем их заново,
    # но не чаще ~8 раз/с, чтобы перетаскивание оставалось плавным.
    _pass_redraw_last = [0.0]

    def _redraw_pass_layers_on_zoom(_axes=None):
        if fig._pass_layers is None or not settings.get("show_pass_layers", True):
            return
        import time as _t
        now = _t.perf_counter()
        if now - _pass_redraw_last[0] < 0.12:
            return
        _pass_redraw_last[0] = now
        draw_pass_layers()

    ax.callbacks.connect("xlim_changed", _redraw_pass_layers_on_zoom)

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
        _ordered = sort_ranges(settings["signatures"])
        _fill_matched = [p for p in matched if range_for(p.frequency_mhz, _ordered) is not None]
        fig.signal_fills_green = create_signal_fills(ax, freq, psd, baseline, _fill_matched,
                                                     color=PEAK_COLOR, visible=visible_fill)
        fig.signal_fills_grey = []
        fig.signal_bands = [*fig.signal_fills_green]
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
        "show_pass_layers",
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
        draw_pass_layers()  # показать/скрыть отдельные цветные слои проходов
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

    # Ключи, влияющие только на ОТОБРАЖАЕМУЮ линию и слои проходов (не на детекцию): при их
    # смене хватает пересчёта линии/слоёв, без перепоиска пиков и сброса zoom.
    _DISPLAY_LAYER_KEYS = {"narrow_spike_removal", "narrow_spike_max_width_khz",
                           "narrow_spike_min_prom_db", "blank_ranges_mhz",
                           "iq_image_removal", "iq_image_min_rejection_db",
                           "iq_image_source_min_db", "iq_image_tolerance_khz"}

    def _recompute_display_layers():
        xlim, ylim = ax.get_xlim(), ax.get_ylim()
        fig.spectrum_display.power = _flatten_line_for_display(raw_psd, _noise_ref)
        fig.spectrum_display.update()
        fig._pass_layers = _load_pass_layers()
        draw_pass_layers()
        ax.set_xlim(xlim)
        ax.set_ylim(ylim)
        fig.canvas.draw_idle()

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
        elif key in _DISPLAY_LAYER_KEYS:
            # Гашение узких спуров: пересчитать линию/слои, без перепоиска пиков и zoom.
            startup.message(f"Настройка изменена: {key} = {value}")
            save_settings_keys([key])
            _recompute_display_layers()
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

    def _apply_live_result(new_psd_arr, noise_ref_val, source_arr, count_val, pass_layers=None,
                           psd_display_arr=None):
        """Применить результат фонового расчёта к UI (вызывается на main-потоке)."""
        nonlocal psd, baseline, source_pass, pass_count
        try:
            xlim, ylim = ax.get_xlim(), ax.get_ylim()
            psd[:] = new_psd_arr
            apply_spur_blanking(psd)  # иначе max-hold вернёт спайки спуров на линию
            baseline[:] = noise_ref_val
            source_pass, pass_count = source_arr, int(count_val)
            if spectrum is not None:
                spectrum.power_db = psd
            # Отрисовываемая линия выровнена сигнал-иммунной полкой (как проходы); psd остаётся
            # реальным для детекции/курсора. Фон считает её из ИСХОДНОГО held; если не передал —
            # падаем назад на нормализованный psd (хуже: шум не уйдёт ниже полки, но без сбоя).
            if psd_display_arr is None:
                psd_display_arr = _flatten_line_for_display(psd, noise_ref_val)
            fig.spectrum_display.power = psd_display_arr
            fig.spectrum_display.baseline = baseline
            fig.spectrum_display.update()
            fig._pass_layers = pass_layers
            draw_pass_layers()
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
            new_psd_arr, noise_ref_val, _ = normalize_noise_floor(held, step_hz, segment_edges)
            pass_layers = _load_pass_layers()  # обновить отдельные слои проходов тем же тиком
            # Линию для отрисовки считаем из ИСХОДНОГО held (не из нормализованного new_psd_arr),
            # в фоне (дорогой перцентиль), чтобы шум был виден и ниже полки и не лагал UI; psd
            # (new_psd_arr) остаётся реальным для детекции/курсора.
            psd_display_arr = _flatten_line_for_display(held, noise_ref_val)
            # Запланировать UI-обновление на main-поток через Tk
            tk_widget = getattr(fig.canvas, "get_tk_widget", None)
            if tk_widget is not None:
                fig.canvas.get_tk_widget().after(
                    0, lambda: _apply_live_result(new_psd_arr, noise_ref_val, source, count,
                                                  pass_layers, psd_display_arr))
            else:
                _apply_live_result(new_psd_arr, noise_ref_val, source, count, pass_layers,
                                   psd_display_arr)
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
            if not args.no_calibration:
                # Top-level import: вьювер запускается из каталога sdrline (view_iq.bat),
                # где корня репозитория нет в sys.path, поэтому "sdrline.nf_calibration"
                # не импортируется — берём модуль как локальный.
                from nf_calibration import (apply_matching_calibration, read_spurs,
                                            CALIBRATION_FILE)
                if not spectrum.blended:
                    try:
                        calibration_path = apply_matching_calibration(spectrum)
                        spectrum.spur_mhz = read_spurs(calibration_path)
                        startup.message(f"Применена калибровка 50 Ом: {calibration_path}")
                    except ValueError as exc:
                        spectrum.calibration_warning = str(exc)
                        startup.message(f"ВНИМАНИЕ: {exc} Спектр открыт без коррекции.")
                # Маска спуров работает по абсолютным частотам (МГц), поэтому применима
                # и к склеенному спектру, где саму полку по сигнатуре подобрать нельзя.
                if getattr(spectrum, "spur_mhz", None) is None or not len(spectrum.spur_mhz):
                    spectrum.spur_mhz = read_spurs(CALIBRATION_FILE)
                startup.message(f"Маска спуров: {len(spectrum.spur_mhz)} частот")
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
