"""Capture a dedicated sweep with a 50-ohm load and save its noise profile."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace

for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, 'reconfigure'):
        stream.reconfigure(encoding='utf-8', errors='replace')

from sdrline.nf_calibration import CALIBRATION_FILE, _signature, save_calibration
from sweep_spectrum import load_sweep, select_sweep

ROOT = Path(__file__).resolve().parent
CALIBRATION_PASSES = 3


def main():
    try:
        settings = json.loads((ROOT / 'capture_iq.json').read_text(encoding='utf-8-sig'))
        channel = settings.get('rx_channel_index', 0)
        connector = {0: 'RX1', 1: 'RX2'}.get(channel, f'RX channel {channel}')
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
        try:
            manifest, _, header, segments = select_sweep(data_dir, ROOT / 'metadata')
        except ValueError:
            target_gain = None
            target_signature = None
            print('Последний захват не найден; используется усиление из capture_iq.json.', flush=True)
        else:
            gains = {row['gain_db'] for row in segments}
            if len(gains) != 1:
                raise ValueError('В последнем захвате разные уровни усиления; выполните новый захват.')
            target_gain = gains.pop()
            target_signature = _signature(SimpleNamespace(header=header, segments=segments, blended=False))
            settings['rx_gain_db'] = target_gain
            print(f'Усиление последнего захвата {manifest.name}: {target_gain} дБ.', flush=True)
        sweeps = []
        for number in range(1, CALIBRATION_PASSES + 1):
            print(f'Калибровочный проход {number}/{CALIBRATION_PASSES}', flush=True)
            # Each temporary directory is discarded after its spectrum is loaded;
            # only the three small PSD arrays are kept in memory.
            with tempfile.TemporaryDirectory(prefix='sdrline_nf_') as folder:
                work = Path(folder)
                capture_settings = {**settings, 'output_root_directory': str(work / 'data'),
                                    'output_directory_prefix': 'nf_calibration', 'save_raw_iq': True}
                config = work / 'capture_iq.json'
                config.write_text(json.dumps(capture_settings, ensure_ascii=False, indent=2), encoding='utf-8')
                result = subprocess.run([str(ROOT / 'build' / 'capture_iq.exe'), '--config', str(config)],
                                        cwd=ROOT, check=False)
                if result.returncode:
                    raise ValueError(f'Захват завершился с ошибкой {result.returncode}; прежняя калибровка сохранена.')
                manifests = list((work / 'metadata').glob('*.manifest.jsonl'))
                if len(manifests) != 1:
                    raise ValueError('Не найден единственный завершённый калибровочный проход.')
                sweep = load_sweep(work / 'data', work / 'metadata', manifests[0], blend=False)
                if target_gain is not None and any(row['gain_db'] != target_gain for row in sweep.segments):
                    raise ValueError(f'Приёмник не смог выполнить калибровку на {target_gain} дБ. '
                                     'Предыдущая калибровка сохранена.')
                if target_signature is not None and _signature(sweep) != target_signature:
                    raise ValueError('Калибровочный проход не соответствует последнему захвату '
                                     '(приёмник, канал, частоты, FFT или усиление). '
                                     'Предыдущая калибровка сохранена.')
                sweeps.append(sweep)
        print('Расчёт скользящей средней и устранение временных помех...', flush=True)
        reference = save_calibration(sweeps[0], additional_spectra=sweeps[1:])
        print(f'Калибровка сохранена: {CALIBRATION_FILE}\nОпорный уровень: {reference:.2f} dBFS/Hz', flush=True)
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f'Ошибка калибровки: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
