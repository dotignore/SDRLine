"""Calibration of a stitched spectrum using a separate 50-ohm sweep."""
import json
import hashlib
import os
from pathlib import Path
import tempfile
import zipfile

import logging
import numpy as np
from scipy.ndimage import uniform_filter1d

import noise_methods

log = logging.getLogger('nf_calibration')

CALIBRATION_FILE = Path(__file__).resolve().with_name('nf_calibration.npz')
CALIBRATION_DIRECTORY = Path(__file__).resolve().with_name('nf_calibrations')
CALIBRATION_VERSION = 1
SPUR_THRESHOLD_DB = 4.0  # бин выше полки на столько в КАЖДОМ проходе = постоянный спур (иголки ~4-5 дБ)
SPUR_FLOOR_WIN_BINS = 601  # окно низко-перцентильного пола для детекции спуров (~600 кГц на сетке 1 кГц)
SPUR_FLOOR_PCT = 20        # перцентиль пола: не задирается на плотных гребёнках, обнажает все зубцы
SPUR_TOL_BINS = 2          # допуск дрожания зубца между проходами (±бин) перед сравнением проходов
SPUR_MIN_FRACTION = 0.6    # спур засчитывается, если торчит хотя бы в этой доле проходов


def _signature(spectrum):
    header = spectrum.header
    serial = header.get('device_serial')
    channel = header.get('rx_channel_index')
    if not isinstance(serial, str) or not serial or channel is None:
        raise ValueError('В записи нет серийного номера приёмника и RX-канала: выполните новый захват.')
    # Перекрытие сегментов (segment_step_hz < segment_width_hz в захвате) заставляет load_sweep
    # всегда отдавать blended-спектр. Для каталога спуров и опорной полки это годится: спуры
    # берутся по абсолютным частотам (frequency_mhz/power_db), а полка — скользящей медианой по
    # всему диапазону (швы уже сглажены блендингом). Поэтому blended больше НЕ блокируем.
    log.debug('_signature: serial=%s channel=%s blended=%s segments=%d',
              serial, channel, getattr(spectrum, 'blended', None), len(spectrum.segments))
    keys = ('start_hz', 'stop_hz', 'sample_rate_hz', 'analog_bandwidth_hz',
            'fft_size', 'fft_hop', 'grid_hz', 'window', 'psd_unit')
    try:
        result = {key: header[key] for key in keys}
        result.update(device_serial=serial, rx_channel_index=channel,
                      segments=[[r['start_hz'], r['stop_hz'], r['center_hz'], r['gain_db']]
                                for r in spectrum.segments])
    except KeyError as exc:
        raise ValueError(f'В записи не хватает параметра для калибровки: {exc}') from exc
    return result


def noise_profile(spectrum):
    """Reject narrow carriers, then take a moving mean within each RF block."""
    psd = np.asarray(spectrum.power_db, dtype=np.float64)
    if not len(psd) or not np.isfinite(psd).all():
        raise ValueError('Некорректные данные шумового спектра.')
    profile = np.empty_like(psd)
    covered = 0
    # blended-спектр (перекрытие сегментов) приходит с пустым slices — тогда считаем полку одной
    # скользящей медианой по всему диапазону (швы уже сглажены, ступенек на стыках нет).
    parts = spectrum.slices if spectrum.slices else (slice(0, len(psd)),)
    log.debug('noise_profile: N=%d blocks=%d (blended=%s)',
              len(psd), len(parts), getattr(spectrum, 'blended', None))
    for part in parts:
        start, stop, stride = part.indices(len(psd))
        if stride != 1 or start != covered or stop <= start:
            raise ValueError('Некорректные границы блоков спектра.')
        median = noise_methods.running_median(psd[start:stop], spectrum.step_hz)
        width = max(1, min(len(median), int(round(noise_methods.WINDOW_HZ / spectrum.step_hz))))
        profile[start:stop] = uniform_filter1d(median, size=width, mode='nearest')
        covered = stop
    if covered != len(psd) or not np.isfinite(profile).all():
        raise ValueError('Калибровка не покрывает весь спектр.')
    return profile


def spur_frequencies(spectra, profiles, threshold_db=SPUR_THRESHOLD_DB):
    """Собственные спуры приёмника (birdies), видимые с нагрузкой 50 Ом.

    Это узкие пики, которые стоят выше шумовой полки в КАЖДОМ калибровочном
    проходе. Выброс, попавший лишь в один проход, — случайный, он отбрасывается;
    пик, присутствующий во всех проходах, — детерминированный, и его центральная
    частота (МГц) возвращается для маскирования при просмотре эфира.
    """
    # Пол для детекции спуров берём НЕ из profile (скользящее среднее — на плотных гребёнках, напр.
    # 995-1000 МГц, оно задирается и прячет зубцы), а как НИЗКИЙ перцентиль в ШИРОКОМ окне: он не
    # поднимается на комбах (зубцы = малая доля бинов окна) и обнажает ВСЕ зубцы. С нагрузкой 50 Ом
    # реального эфира нет, поэтому всё, что торчит над этим полом во ВСЕХ проходах, — внутренний спур.
    from scipy.ndimage import percentile_filter
    masks = []
    frequency = None
    for spectrum, profile in zip(spectra, profiles):
        psd = np.asarray(spectrum.power_db, dtype=np.float64)
        win = min(len(psd) - 1 + (len(psd) % 2), (SPUR_FLOOR_WIN_BINS | 1))
        floor = percentile_filter(psd, SPUR_FLOOR_PCT, size=max(3, win), mode='nearest')
        hot = (psd - floor) > threshold_db
        # Зубцы плотных гребёнок «дрожат» на ±1-2 бина между проходами, поэтому перед сравнением
        # проходов расширяем маску на ±SPUR_TOL_BINS — иначе строгое «во всех проходах» их теряет.
        if SPUR_TOL_BINS > 0:
            dil = hot.copy()
            for shift in range(1, SPUR_TOL_BINS + 1):
                dil[shift:] |= hot[:-shift]
                dil[:-shift] |= hot[shift:]
            hot = dil
        masks.append(hot)
        if frequency is None:
            frequency = np.asarray(spectrum.frequency_mhz, dtype=np.float64)
    if not masks or frequency is None:
        return np.empty(0, dtype=np.float64)
    # Детерминированный спур — тот, что торчит НЕ обязательно во всех проходах (шум может на один
    # проход увести зубец под порог), а в их БОЛЬШИНСТВЕ (>= SPUR_MIN_FRACTION). Случайную помеху
    # одного прохода это по-прежнему отсекает, а дрожащий комб ловит целиком.
    votes = np.sum(np.stack(masks), axis=0)
    need = max(1, int(np.ceil(SPUR_MIN_FRACTION * len(masks))))
    persistent = votes >= need
    frequencies = []
    index = 0
    count = len(persistent)
    while index < count:
        if persistent[index]:
            end = index
            while end + 1 < count and persistent[end + 1]:
                end += 1
            # Группу подряд идущих бинов сворачиваем в одну частоту — центр группы.
            frequencies.append(0.5 * (frequency[index] + frequency[end]))
            index = end + 1
        else:
            index += 1
    log.debug('spur_frequencies: passes=%d threshold=%.1f dB → persistent spurs=%d',
              len(masks), threshold_db, len(frequencies))
    return np.asarray(frequencies, dtype=np.float64)


def read_spurs(path):
    """Частоты спуров (МГц), сохранённые рядом с калибровкой; пусто, если их нет."""
    try:
        with np.load(path, allow_pickle=False) as data:
            if 'spur_mhz' not in data.files:
                return np.empty(0, dtype=np.float64)
            spurs = np.asarray(data['spur_mhz'], dtype=np.float64)
    except (OSError, EOFError, zipfile.BadZipFile, KeyError, TypeError, ValueError):
        return np.empty(0, dtype=np.float64)
    spurs = spurs[np.isfinite(spurs)]
    spurs.sort()
    return spurs


def _archive_path(signature, directory=None):
    if directory is None:
        directory = CALIBRATION_DIRECTORY
    canonical = json.dumps(signature, sort_keys=True, separators=(',', ':'), ensure_ascii=True)
    return Path(directory) / (hashlib.sha256(canonical.encode('utf-8')).hexdigest() + '.npz')


def archive_calibration(path, directory=None):
    """Keep a copy for this exact receiver, gain and acquisition plan."""
    path = Path(path)
    try:
        with np.load(path, allow_pickle=False) as data:
            if int(data['version']) != CALIBRATION_VERSION:
                raise ValueError('Неподдерживаемая версия калибровки.')
            signature = json.loads(str(data['signature']))
            if not isinstance(signature, dict):
                raise ValueError('Неверные параметры калибровки.')
            if not np.isfinite(data['noise_db']).all() or not np.isfinite(float(data['reference_db'])):
                raise ValueError('Некорректные значения калибровки.')
            _ = data['frequency_mhz']
    except (OSError, EOFError, zipfile.BadZipFile, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError(f'Не удалось сохранить калибровку {path}: {exc}') from exc
    base = _archive_path(signature, directory)
    payload = path.read_bytes()
    digest = hashlib.sha256(payload).hexdigest()[:16]
    destination = base.with_name(f'{base.stem}-{digest}.npz')
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.is_file():
        return destination
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=destination.parent, suffix='.npz', delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(payload)
        os.replace(temporary, destination)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return destination


def save_calibration(spectrum, path=CALIBRATION_FILE, *, additional_spectra=()):
    log.info('save_calibration: НАЧАЛО (главный проход + %d доп.)', len(additional_spectra))
    signature = _signature(spectrum)
    spectra = [spectrum, *additional_spectra]
    profiles = [noise_profile(spectrum)]
    for i, other in enumerate(additional_spectra, start=2):
        if (_signature(other) != signature
                or not np.array_equal(other.frequency_mhz, spectrum.frequency_mhz)):
            raise ValueError('Параметры или усиление отличаются между калибровочными проходами. '
                             'Предыдущая калибровка сохранена.')
        profiles.append(noise_profile(other))
        log.debug('save_calibration: профиль прохода %d посчитан', i)
    # A transient interference during one pass must not become a permanent
    # correction applied to all subsequent measurements.
    profile = np.median(np.stack(profiles), axis=0)
    reference = float(np.median(profile))
    # Детерминированные спуры приёмника: пики выше полки во всех проходах.
    spurs = spur_frequencies(spectra, profiles)
    log.info('save_calibration: опорный уровень=%.2f dBFS/Hz, спуров в каталоге=%d', reference, len(spurs))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix='.npz', delete=False) as stream:
            temporary = Path(stream.name)
            np.savez_compressed(stream, version=CALIBRATION_VERSION,
                                signature=json.dumps(signature, sort_keys=True),
                                frequency_mhz=np.asarray(spectrum.frequency_mhz, dtype=np.float64),
                                noise_db=profile.astype(np.float32), reference_db=reference,
                                spur_mhz=spurs.astype(np.float64))
        if path.resolve() == CALIBRATION_FILE.resolve():
            if path.exists():
                archive_calibration(path)
            archive_calibration(temporary)
        os.replace(temporary, path)
        log.info('save_calibration: ЗАПИСАНО %s', path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return reference


def apply_matching_calibration(spectrum, path=None, directory=None):
    """Apply the newest matching profile, or a matching archived profile."""
    if path is None:
        path = CALIBRATION_FILE
    signature = _signature(spectrum)
    base = _archive_path(signature, directory)
    archived = sorted(base.parent.glob(f'{base.stem}-*.npz'),
                      key=lambda item: item.stat().st_mtime_ns, reverse=True) if base.parent.exists() else []
    candidates = [Path(path), *archived, base]
    failures = []
    for candidate in candidates:
        if not candidate.is_file():
            continue
        try:
            apply_calibration(spectrum, candidate)
            return candidate
        except ValueError as exc:
            failures.append(f'{candidate.name}: {exc}')
    detail = '; '.join(failures) if failures else 'калибровочный файл не найден'
    raise ValueError(f'Нет подходящей калибровки ({detail}). Запустите nf_calibration_iq.bat с нагрузкой 50 Ом.')


def apply_calibration(spectrum, path=CALIBRATION_FILE):
    signature = _signature(spectrum)
    try:
        with np.load(path, allow_pickle=False) as data:
            version = int(data['version'])
            stored_signature = json.loads(str(data['signature']))
            frequency = data['frequency_mhz']
            profile = data['noise_db']
            reference = float(data['reference_db'])
            if (version != CALIBRATION_VERSION or stored_signature != signature
                    or frequency.shape != spectrum.frequency_mhz.shape
                    or not np.array_equal(frequency, spectrum.frequency_mhz)
                    or profile.shape != spectrum.power_db.shape
                    or not np.isfinite(profile).all() or not np.isfinite(reference)):
                raise ValueError('Калибровка не соответствует приёмнику, частотному плану, FFT или усилению. '
                                 'Повторите калибровку с теми же настройками и усилением.')
            spectrum.power_db = np.asarray(spectrum.power_db, dtype=np.float64) + reference - profile
    except (OSError, EOFError, zipfile.BadZipFile, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise ValueError(f'Не удалось прочитать калибровочный файл {path}: {exc}') from exc
    return reference
