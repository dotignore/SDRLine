"""Load one complete sweep; never mix recordings from different acquisitions."""
from dataclasses import dataclass
import json
from pathlib import Path
import hashlib
import os
import numpy as np
from scipy import signal
from scipy.ndimage import median_filter

@dataclass
class SweepSpectrum:
    frequency_mhz: np.ndarray
    power_db: np.ndarray
    step_hz: float
    slices: tuple
    manifest: Path
    header: dict
    segments: tuple
    blended: bool = False


def read_manifest(path):
    rows = [json.loads(line) for line in Path(path).read_text(encoding='utf-8-sig').splitlines() if line.strip()]
    if not rows or rows[0].get('type') != 'sweep' or rows[-1].get('type') != 'summary':
        raise ValueError(f'Incomplete manifest: {path}')
    header, summary = rows[0], rows[-1]
    receivers = [row for row in rows if row.get('type') == 'receiver']
    if len(receivers) > 1:
        raise ValueError(f'Duplicate receiver metadata: {path}')
    if receivers:
        header = {**header, 'device_serial': receivers[0].get('serial'),
                  'rx_channel_index': receivers[0].get('rx_channel_index')}
    segments = tuple(row for row in rows if row.get('type') == 'segment')
    if not summary.get('success') or not summary.get('complete'):
        raise ValueError(f'Sweep is not complete: {path}')
    if len(segments) != header['planned_segments'] or len(segments) != summary['completed_segments']:
        raise ValueError(f'Wrong segment count: {path}')
    # Сегменты идут в порядке захвата с возрастающим start_hz и покрывают [start,stop]
    # без дыр. ПЕРЕКРЫТИЕ разрешено (start_hz <= уже покрытой границы) — для блендинга
    # швов по РЧ (segment_step_hz < segment_width_hz в захвате). Дыры и неверный порядок
    # запрещены. При шаге = ширине перекрытия нет — поведение прежнее (стык-в-стык).
    edge = header['start_hz']       # самая правая уже покрытая частота
    prev_start = -1
    for index, row in enumerate(segments, 1):
        if row['index'] != index or row['start_hz'] <= prev_start or row['stop_hz'] <= row['start_hz']:
            raise ValueError(f'Wrong segment order: {path}')
        if row['start_hz'] > edge:
            raise ValueError(f'Gap between segments: {path}')
        prev_start = row['start_hz']
        edge = max(edge, row['stop_hz'])
    if edge != header['stop_hz']:
        raise ValueError(f'Missing end of sweep: {path}')
    return header, segments


def select_sweep(data_directory, metadata_directory, manifest=None, progress=None):
    data_directory = Path(data_directory).resolve()
    paths = [Path(manifest)] if manifest else sorted(Path(metadata_directory).glob('*.manifest.jsonl'), key=lambda p: p.stat().st_mtime_ns, reverse=True)
    if not paths:
        raise ValueError(f'No sweep manifests in {metadata_directory}')
    reasons = []
    for path in paths:
        try:
            header, segments = read_manifest(path)
            root = Path(header.get('data_directory', data_directory)).resolve()
            if manifest is None and root != data_directory:
                raise ValueError('different data directory')
            for row in segments:
                name = row.get('iq_file')
                if name:  # сырое IQ сохранено (save_raw_iq=true) — проверяем его размер
                    if Path(name).name != name:
                        raise ValueError('invalid IQ filename')
                    raw = root / name
                    if raw.stat().st_size != row['samples'] * 4:
                        raise ValueError(f'Wrong IQ size: {raw}')
                else:  # save_raw_iq=false: IQ нет — нужен готовый сегментный PSD
                    psd_name = row.get('psd_file')
                    if not psd_name or Path(psd_name).name != psd_name:
                        raise ValueError('missing IQ and PSD filename')
                    bins = (row['stop_hz'] - row['start_hz']) // header['grid_hz']
                    cache = root / psd_name
                    if cache.stat().st_size != bins * 4:
                        raise ValueError(f'Wrong PSD size: {cache}')
            return path.resolve(), root, header, segments
        except (OSError, ValueError, KeyError, TypeError) as exc:
            if manifest:
                raise ValueError(f'Cannot use sweep {path}: {exc}') from exc
            reasons.append(str(exc))
            if progress:
                progress(f'Skip {path.name}: {exc}')
    raise ValueError('No complete sweep with all IQ files: ' + '; '.join(reasons[:3]))


DC_GUARD_BINS = 2  # ± бинов сетки вокруг центра сегмента, где гасится DC-спайк гетеродина


def blank_dc_spike(psd_db, start_hz, grid_hz, center_hz, guard_bins=DC_GUARD_BINS):
    """Срезать DC-спайк (утечку гетеродина) в центре сегмента.

    В zero-IF приёмнике центр каждого куска (baseband 0) содержит паразитный
    всплеск утечки LO, не связанный с эфиром. Заменяем ±guard_bins бинов вокруг
    центра линейной интерполяцией по соседям, чтобы он не помечался как сигнал.
    Модифицирует массив на месте.
    """
    center_bin = int(round((center_hz - start_hz) / grid_hz - 0.5))
    lo, hi = center_bin - guard_bins, center_bin + guard_bins
    if lo - 1 < 0 or hi + 1 >= len(psd_db):
        return  # Центр у самого края сегмента — нет надёжных соседей для интерполяции.
    index = np.arange(lo, hi + 1)
    psd_db[lo:hi + 1] = np.interp(index, [lo - 1, hi + 1],
                                  [psd_db[lo - 1], psd_db[hi + 1]]).astype(psd_db.dtype)


def _full_iq_psd(root, header, row):
    iq_raw = np.fromfile(root / row['iq_file'], dtype='<i2').reshape(-1, 2)
    iq = np.empty(len(iq_raw), dtype=np.complex64)
    iq.real = iq_raw[:, 0] / 2048.0
    iq.imag = iq_raw[:, 1] / 2048.0
    frequencies, power = signal.welch(iq, fs=header['sample_rate_hz'], window='hann',
        nperseg=header['fft_size'], noverlap=header['fft_size']-header['fft_hop'],
        detrend=False, return_onesided=False, scaling='density', average='mean')
    return np.fft.fftshift(frequencies), np.fft.fftshift(power)


def _segment_psd(root, header, row, recompute, native=None):
    grid = header['grid_hz']
    bins = (row['stop_hz'] - row['start_hz']) // grid
    if bins != row['psd_bins'] or bins * grid != row['stop_hz'] - row['start_hz']:
        raise ValueError('RF boundaries are not on the common grid')
    iq_name = row.get('iq_file')
    cache = root / row['psd_file']
    psd, source = None, None
    if not recompute and cache.is_file() and cache.stat().st_size == bins * 4:
        # Без IQ (save_raw_iq=false) доверяем готовому PSD; с IQ — только если кэш не старше.
        fresh = True if not iq_name else cache.stat().st_mtime_ns >= (root / iq_name).stat().st_mtime_ns
        if fresh:
            candidate = np.fromfile(cache, dtype='<f4')
            if np.isfinite(candidate).all():
                psd, source = candidate, 'PSD'
    if psd is None:
        if native is None and not iq_name:
            raise ValueError(f"No IQ and no usable PSD cache for segment {row['index']}")
        frequencies, power = _full_iq_psd(root, header, row) if native is None else native
        target = row['start_hz'] + (np.arange(bins) + .5) * grid - row['center_hz']
        psd = (10*np.log10(np.maximum(np.interp(target, frequencies, power), 1e-30))).astype(np.float32)
        source = 'FFT -> crop'
    blank_dc_spike(psd, row['start_hz'], grid, row['center_hz'])
    return psd, source


def overlap_windows(header, segments):
    """Symmetric transitions around actual seams, inside both analogue passbands."""
    usable = min(header['sample_rate_hz'], header.get('analog_bandwidth_hz', header['sample_rate_hz']))
    windows = []
    for index, (left, right) in enumerate(zip(segments, segments[1:])):
        seam = left['stop_hz']
        lower = max(left['center_hz']-usable/2, right['center_hz']-usable/2)
        upper = min(left['center_hz']+usable/2, right['center_hz']+usable/2)
        half = min(seam-lower, upper-seam, 3_000_000,
                   (left['stop_hz']-left['start_hz'])/2,
                   (right['stop_hz']-right['start_hz'])/2)
        if half > header['grid_hz']:
            windows.append((index, seam-half, seam+half))
    return windows


def blend_overlaps(frequency_hz, psd_db, offsets_hz, linear_power, segments, windows,
                   spur_reject_db=6.0):
    """Raised-cosine power weights: bounded, sum to one, no invented gain offsets.

    В зоне перекрытия одну и ту же РЧ-частоту меряют два куска при разных настройках
    гетеродина. Реальный сигнал виден в обоих примерно одинаково; зеркало/спур
    привязан к LO и есть только в одном — там замеры расходятся. Где расхождение
    больше spur_reject_db, берём меньший (чистый) замер и подавляем артефакт; где
    замеры согласованы, сохраняем плавное смешивание и ровную полку шума.
    spur_reject_db <= 0 отключает отбраковку (прежнее поведение).
    """
    for index, lower, upper in windows:
        first, stop = np.searchsorted(frequency_hz, [lower, upper])
        target = frequency_hz[first:stop]
        if not len(target):
            continue
        left = np.interp(target-segments[index]['center_hz'], offsets_hz, linear_power[index])
        right = np.interp(target-segments[index+1]['center_hz'], offsets_hz, linear_power[index+1])
        weight = .5-.5*np.cos(np.pi*(target-lower)/(upper-lower))
        combined = left*(1-weight)+right*weight
        if spur_reject_db > 0 and len(target) >= 5:
            # Спур/зеркало узкополосны: расхождение двух замеров локально всплескивает.
            # Широкая разница усиления тюнингов даёт ПОСТОЯННОЕ расхождение — не спур.
            # Поэтому сравниваем расхождение с его локальной медианой.
            lower_env = np.minimum(left, right)
            disagreement_db = 10*np.log10(np.maximum(left, right)/np.maximum(lower_env, 1e-30))
            local = median_filter(disagreement_db, size=min(51, len(target)), mode='nearest')
            spur = disagreement_db - local > spur_reject_db
            combined = np.where(spur, lower_env, combined)
        psd_db[first:stop] = 10*np.log10(np.maximum(combined, 1e-30))


def _overlap_spectra(root, header, segments, path, recompute, progress):
    fingerprint = hashlib.sha256(json.dumps([
        1, header['sample_rate_hz'], header['fft_size'], header['fft_hop'],
        [(row['iq_file'], row['center_hz'], (root/row['iq_file']).stat().st_size,
          (root/row['iq_file']).stat().st_mtime_ns) for row in segments]
    ]).encode()).hexdigest()
    cache = path.with_name(path.name.replace('.manifest.jsonl', '.overlap_psd.npz'))
    if not recompute:
        try:
            with np.load(cache, allow_pickle=False) as stored:
                offsets, power = stored['offsets'], stored['power']
                if (str(stored['fingerprint']) == fingerprint and
                    offsets.shape == (header['fft_size'],) and
                    np.isfinite(offsets).all() and np.all(np.diff(offsets) > 0) and
                    power.shape == (len(segments), header['fft_size']) and
                    np.isfinite(power).all() and (power >= 0).all()):
                    if progress:
                        progress(f'Overlap FFT cache: {cache.name}')
                    return offsets, power
        except (OSError, ValueError, KeyError):
            pass
    power = np.empty((len(segments), header['fft_size']), dtype=np.float32)
    for index, row in enumerate(segments):
        offsets, power[index] = _full_iq_psd(root, header, row)
        if progress and (index == 0 or (index+1) % 10 == 0 or index+1 == len(segments)):
            progress(f'Overlap FFT from IQ: {index+1}/{len(segments)}')
    try:
        temporary = cache.with_suffix(f'.{os.getpid()}.tmp')
        with temporary.open('wb') as stream:
            np.savez(stream, offsets=offsets, power=power, fingerprint=fingerprint)
        temporary.replace(cache)
    except OSError as exc:
        if progress:
            progress(f'Cannot cache overlap FFT: {exc}')
    finally:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
    return offsets, power


def blend_overlapping_psd(header, segments, step, segment_psds_db, spur_reject_db=6.0):
    """Склейка ПЕРЕКРЫВАЮЩИХСЯ сегментов из готовых PSD (без IQ).

    Каждый сегмент пишется на свою РЧ-полосу; при segment_step_hz < segment_width_hz
    соседние полосы перекрываются. В перекрытии одну частоту меряют ДВА тюнинга: у одного
    она ближе к центру (чисто), у другого — у края (спад фильтра). Кроссфейд raised-cosine
    по ЛИНЕЙНОЙ мощности плавно переводит от левого сегмента к правому, поэтому спад краёв
    (швы/«плавники») тонет в более чистом соседе. Где два замера сильно расходятся локально
    (зеркало/спур в одном тюнинге) — берём меньший. Возвращает PSD (дБ) на общей сетке
    [start,stop) с шагом step. Перекрытия только попарные (step > width/2).
    """
    start_hz = header['start_hz']
    total = (header['stop_hz'] - start_hz) // step
    out = np.full(total, np.nan, dtype=np.float64)
    order = sorted(range(len(segments)), key=lambda i: segments[i]['start_hz'])
    placed_hi = 0
    for pos, i in enumerate(order):
        row = segments[i]
        db = np.asarray(segment_psds_db[i], dtype=np.float64)
        lo = (row['start_hz'] - start_hz) // step
        hi = lo + len(db)
        if pos == 0 or lo >= placed_hi:          # нет перекрытия с уже уложенным
            out[lo:hi] = db
            placed_hi = max(placed_hi, hi)
            continue
        ov_lo, ov_hi = lo, min(hi, placed_hi)    # зона перекрытия с предыдущим
        n = ov_hi - ov_lo
        if n > 0:
            weight = 0.5 - 0.5 * np.cos(np.pi * (np.arange(n) + 0.5) / n)  # 0->1 слева направо
            left = np.power(10.0, out[ov_lo:ov_hi] / 10.0)     # уже уложенный (левый сосед)
            right = np.power(10.0, db[:n] / 10.0)              # этот сегмент в перекрытии
            combined = left * (1 - weight) + right * weight
            if spur_reject_db > 0 and n >= 5:
                lower_env = np.minimum(left, right)
                disagree = 10 * np.log10(np.maximum(left, right) / np.maximum(lower_env, 1e-30))
                local = median_filter(disagree, size=min(51, n), mode='nearest')
                combined = np.where(disagree - local > spur_reject_db, lower_env, combined)
            out[ov_lo:ov_hi] = 10 * np.log10(np.maximum(combined, 1e-30))
        if hi > placed_hi:                        # неперекрытый хвост этого сегмента
            out[placed_hi:hi] = db[placed_hi - lo:]
        placed_hi = max(placed_hi, hi)
    if not np.isfinite(out).all():
        raise ValueError('Overlapping stitch left gaps on the grid')
    return out.astype(np.float32)


def _load_sweep_overlapped(path, root, header, segments, step, recompute, progress):
    """Путь склейки для сегментов с РЧ-перекрытием: читаем PSD каждого и блендим из PSD."""
    seg_psds = []
    for row in segments:
        values, source = _segment_psd(root, header, row, recompute, None)
        seg_psds.append(values)
        if progress and (row['index'] == 1 or row['index'] % 10 == 0 or row['index'] == len(segments)):
            progress(f'Block {row["index"]}/{len(segments)}: '
                     f'{row["start_hz"]/1e6:g}..{row["stop_hz"]/1e6:g} MHz; {source}')
    psd = blend_overlapping_psd(header, segments, step, seg_psds)
    total = (header['stop_hz'] - header['start_hz']) // step
    frequency_hz = header['start_hz'] + (np.arange(total, dtype=np.float64) + .5) * step
    if progress:
        progress(f'Blended {len(segments)-1} overlaps from PSD (RF overlap between chunks); '
                 f'no raw IQ needed')
    return SweepSpectrum(frequency_hz / 1e6, psd, step, (), path, header, tuple(segments), blended=True)


def load_sweep(data_directory, metadata_directory, manifest=None, recompute=False, progress=None, blend=True):
    path, root, header, segments = select_sweep(data_directory, metadata_directory, manifest, progress)
    step = int(header['grid_hz'])
    if step <= 0 or header['psd_dtype'] != 'float32_le' or header['psd_unit'] != 'dBFS/Hz':
        raise ValueError('Unsupported spectrum grid or format')
    if progress:
        progress(f'Sweep: {path.name}; {len(segments)} blocks; '
                 f'{header["start_hz"]/1e6:g}..{header["stop_hz"]/1e6:g} MHz')
    # РЧ-перекрытие сегментов (segment_step_hz < segment_width_hz в захвате): блендим швы из
    # PSD. Делаем это ВСЕГДА при перекрытии (даже blend=False): конкатенация стык-в-стык тут
    # невозможна — длины не сойдутся. При стыке-в-стык перекрытия нет — прежний путь ниже.
    if any(segments[i]['stop_hz'] > segments[i + 1]['start_hz']
           for i in range(len(segments) - 1)):
        return _load_sweep_overlapped(path, root, header, segments, step, recompute, progress)
    total = (header['stop_hz']-header['start_hz']) // step
    psd = np.empty(total, dtype=np.float32)
    slices, offset = [], 0
    windows = overlap_windows(header, segments) if blend else []
    if windows:
        offsets, linear_power = _overlap_spectra(root, header, segments, path, recompute, progress)
    for index, row in enumerate(segments):
        native = (offsets, linear_power[index]) if windows else None
        values, source = _segment_psd(root, header, row, recompute, native)
        stop = offset + len(values)
        psd[offset:stop] = values
        slices.append(slice(offset, stop))
        offset = stop
        if progress and (row['index'] == 1 or row['index'] % 10 == 0 or row['index'] == len(segments)):
            progress(f'Block {row["index"]}/{len(segments)}: {row["start_hz"]/1e6:g}..{row["stop_hz"]/1e6:g} MHz; {source}')
    if offset != total:
        raise ValueError('Stitched spectrum has wrong length')
    frequency_hz = header['start_hz'] + (np.arange(total, dtype=np.float64)+.5)*step
    if windows:
        blend_overlaps(frequency_hz, psd, offsets, linear_power, segments, windows)
        if progress:
            progress(f'Blended {len(windows)} seams using real IQ overlap, up to 6 MHz per seam; original power outside overlaps retained')
    return SweepSpectrum(frequency_hz/1e6, psd, step, tuple(slices), path, header, segments, bool(windows))
