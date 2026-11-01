"""Calibration of a stitched spectrum using a separate 50-ohm sweep."""
import json
import hashlib
import os
from pathlib import Path
import tempfile
import zipfile

import numpy as np
from scipy.ndimage import uniform_filter1d

import noise_methods

CALIBRATION_FILE = Path(__file__).resolve().with_name('nf_calibration.npz')
CALIBRATION_DIRECTORY = Path(__file__).resolve().with_name('nf_calibrations')
CALIBRATION_VERSION = 1


def _signature(spectrum):
    header = spectrum.header
    serial = header.get('device_serial')
    channel = header.get('rx_channel_index')
    if not isinstance(serial, str) or not serial or channel is None:
        raise ValueError('В записи нет серийного номера приёмника и RX-канала: выполните новый захват.')
    if spectrum.blended:
        raise ValueError('Калибровка требует склейки без перекрытия.')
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
    for part in spectrum.slices:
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
    signature = _signature(spectrum)
    profiles = [noise_profile(spectrum)]
    for other in additional_spectra:
        if (_signature(other) != signature
                or not np.array_equal(other.frequency_mhz, spectrum.frequency_mhz)):
            raise ValueError('Параметры или усиление отличаются между калибровочными проходами. '
                             'Предыдущая калибровка сохранена.')
        profiles.append(noise_profile(other))
    # A transient interference during one pass must not become a permanent
    # correction applied to all subsequent measurements.
    profile = np.median(np.stack(profiles), axis=0)
    reference = float(np.median(profile))
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, suffix='.npz', delete=False) as stream:
            temporary = Path(stream.name)
            np.savez_compressed(stream, version=CALIBRATION_VERSION,
                                signature=json.dumps(signature, sort_keys=True),
                                frequency_mhz=np.asarray(spectrum.frequency_mhz, dtype=np.float64),
                                noise_db=profile.astype(np.float32), reference_db=reference)
        if path.resolve() == CALIBRATION_FILE.resolve():
            if path.exists():
                archive_calibration(path)
            archive_calibration(temporary)
        os.replace(temporary, path)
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
