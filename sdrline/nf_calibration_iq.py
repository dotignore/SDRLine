"""Capture a dedicated sweep with a 50-ohm load and save its noise profile.

Полное логирование: ВСЁ (каждый блок, каждый проход, построчный вывод capture_iq.exe,
полные трейсбеки ошибок) пишется в logs/nf_calibration.log. Старый лог очищается при
запуске из nf_calibration_iq.bat (он выставляет NFCAL_APPEND=1 после очистки); при прямом
запуске python лог очищается самим скриптом.
"""
import json
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace

for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, 'reconfigure'):
        stream.reconfigure(encoding='utf-8', errors='replace')

ROOT = Path(__file__).resolve().parent
LOG_FILE = ROOT / 'logs' / 'nf_calibration.log'
CALIBRATION_PASSES = 3

log = logging.getLogger('nf_calibration_iq')


def _setup_logging():
    """Единый лог для bat-шагов и python. Файл — DEBUG (всё), консоль — INFO."""
    LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
    # bat очищает лог сам и ставит NFCAL_APPEND=1 → дописываем; иначе очищаем здесь.
    mode = 'a' if os.environ.get('NFCAL_APPEND') == '1' else 'w'
    root = logging.getLogger()
    root.setLevel(logging.DEBUG)
    for handler in list(root.handlers):
        root.removeHandler(handler)
    file_handler = logging.FileHandler(LOG_FILE, mode=mode, encoding='utf-8')
    file_handler.setLevel(logging.DEBUG)
    # В файл пишем ИМЯ ФАЙЛА-ИСТОЧНИКА и номер строки, который пишет лог (%(filename)s:%(lineno)d).
    file_handler.setFormatter(logging.Formatter(
        '%(asctime)s %(levelname)-5s %(filename)s:%(lineno)d %(name)s: %(message)s', '%H:%M:%S'))
    console = logging.StreamHandler(sys.stdout)
    console.setLevel(logging.INFO)
    console.setFormatter(logging.Formatter('%(message)s'))
    root.addHandler(file_handler)
    root.addHandler(console)
    log.info('=== nf_calibration_iq НАЧАЛО (лог: %s, режим=%s) ===', LOG_FILE, mode)


def _run_capture(exe, config, tag):
    """Запустить capture_iq.exe и записать КАЖДУЮ строку его вывода в лог (stdout+stderr)."""
    cmd = [str(exe), '--config', str(config)]
    log.info('%s: запуск %s', tag, ' '.join(cmd))
    proc = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            text=True, encoding='utf-8', errors='replace', bufsize=1)
    assert proc.stdout is not None
    for line in proc.stdout:
        log.debug('[capture %s] %s', tag, line.rstrip())
    proc.wait()
    log.info('%s: код возврата %d', tag, proc.returncode)
    return proc.returncode


def main():
    _setup_logging()
    # Импортируем после настройки логирования, чтобы логи модулей попали в тот же файл.
    from sdrline.nf_calibration import CALIBRATION_FILE, _signature, save_calibration
    from sweep_spectrum import load_sweep, select_sweep
    try:
        settings = json.loads((ROOT / 'capture_iq.json').read_text(encoding='utf-8-sig'))
        channel = settings.get('rx_channel_index', 0)
        connector = {0: 'RX1', 1: 'RX2'}.get(channel, f'RX channel {channel}')
        log.info('capture_iq.json прочитан: канал=%s (%s), rx_gain_db=%s',
                 channel, connector, settings.get('rx_gain_db'))
        print(f'Calibration: connect a 50-ohm load to the RX input in use ({connector}).', flush=True)
        try:
            input(f'Screw the 50-ohm terminator onto {connector}, remove the antenna, '
                  'then press Enter to start the calibration (Ctrl+C to cancel)...')
        except EOFError:
            pass
        # Calibrate the gain actually used for the latest recording. The
        # receiver may have reduced it during the antenna headroom check.
        data_dir = Path(settings['output_root_directory'])
        if not data_dir.is_absolute():
            data_dir = ROOT / data_dir
        log.info('БЛОК: поиск последнего захвата в %s', data_dir)
        try:
            manifest, _, header, segments = select_sweep(data_dir, ROOT / 'metadata')
        except ValueError as exc:
            target_gain = None
            target_signature = None
            log.info('Последний захват не найден (%s); используется усиление из capture_iq.json.', exc)
            print('Последний захват не найден; используется усиление из capture_iq.json.', flush=True)
        else:
            gains = {row['gain_db'] for row in segments}
            log.info('Последний захват %s: усиления сегментов=%s', manifest.name, sorted(gains))
            if len(gains) != 1:
                raise ValueError('В последнем захвате разные уровни усиления; выполните новый захват.')
            target_gain = gains.pop()
            target_signature = _signature(SimpleNamespace(header=header, segments=segments, blended=False))
            settings['rx_gain_db'] = target_gain
            log.info('Целевое усиление калибровки = %s дБ (из %s)', target_gain, manifest.name)
            print(f'Усиление последнего захвата {manifest.name}: {target_gain} дБ.', flush=True)
        sweeps = []
        for number in range(1, CALIBRATION_PASSES + 1):
            log.info('БЛОК: калибровочный проход %d/%d', number, CALIBRATION_PASSES)
            print(f'Калибровочный проход {number}/{CALIBRATION_PASSES}', flush=True)
            # Each temporary directory is discarded after its spectrum is loaded;
            # only the three small PSD arrays are kept in memory.
            with tempfile.TemporaryDirectory(prefix='sdrline_nf_') as folder:
                work = Path(folder)
                capture_settings = {**settings, 'output_root_directory': str(work / 'data'),
                                    'output_directory_prefix': 'nf_calibration', 'save_raw_iq': True}
                config = work / 'capture_iq.json'
                config.write_text(json.dumps(capture_settings, ensure_ascii=False, indent=2), encoding='utf-8')
                returncode = _run_capture(ROOT / 'build' / 'capture_iq.exe', config, f'проход {number}')
                if returncode:
                    raise ValueError(f'Захват завершился с ошибкой {returncode}; прежняя калибровка сохранена.')
                manifests = list((work / 'metadata').glob('*.manifest.jsonl'))
                if len(manifests) != 1:
                    raise ValueError('Не найден единственный завершённый калибровочный проход.')
                sweep = load_sweep(work / 'data', work / 'metadata', manifests[0], blend=True,
                                   progress=lambda msg: log.debug('[load_sweep %d] %s', number, msg))
                log.info('проход %d загружен: %d точек, blended=%s, сегментов=%d',
                         number, len(sweep.power_db), sweep.blended, len(sweep.segments))
                if target_gain is not None and any(row['gain_db'] != target_gain for row in sweep.segments):
                    raise ValueError(f'Приёмник не смог выполнить калибровку на {target_gain} дБ. '
                                     'Предыдущая калибровка сохранена.')
                if target_signature is not None and _signature(sweep) != target_signature:
                    raise ValueError('Калибровочный проход не соответствует последнему захвату '
                                     '(приёмник, канал, частоты, FFT или усиление). '
                                     'Предыдущая калибровка сохранена.')
                sweeps.append(sweep)
        log.info('БЛОК: расчёт профиля полки, устранение временных помех, каталог спуров')
        print('Расчёт скользящей средней и устранение временных помех...', flush=True)
        reference = save_calibration(sweeps[0], additional_spectra=sweeps[1:])
        log.info('=== УСПЕХ: калибровка сохранена: %s; опорный уровень=%.2f dBFS/Hz ===',
                 CALIBRATION_FILE, reference)
        print(f'Калибровка сохранена: {CALIBRATION_FILE}\nОпорный уровень: {reference:.2f} dBFS/Hz', flush=True)
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        log.exception('=== ОШИБКА КАЛИБРОВКИ: %s ===', exc)
        print(f'Ошибка калибровки: {exc}', file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 — любой непредвиденный сбой тоже должен попасть в лог
        log.exception('=== НЕПРЕДВИДЕННЫЙ СБОЙ: %s ===', exc)
        print(f'Непредвиденный сбой калибровки: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
