"""Capture a dedicated sweep with a 50-ohm load and save its noise profile."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

for stream in (sys.stdout, sys.stderr):
    if hasattr(stream, 'reconfigure'):
        stream.reconfigure(encoding='utf-8', errors='replace')

from nf_calibration import CALIBRATION_FILE, save_calibration
from sweep_spectrum import load_sweep

ROOT = Path(__file__).resolve().parent
CALIBRATION_PASSES = 3


def main():
    print('Калибровка: подключите нагрузку 50 Ом к используемому RX-входу.', flush=True)
    try:
        settings = json.loads((ROOT / 'capture_iq.json').read_text(encoding='utf-8-sig'))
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
                sweeps.append(load_sweep(work / 'data', work / 'metadata', manifests[0], blend=False))
        print('Расчёт скользящей средней и устранение временных помех...', flush=True)
        reference = save_calibration(sweeps[0], additional_spectra=sweeps[1:])
        print(f'Калибровка сохранена: {CALIBRATION_FILE}\nОпорный уровень: {reference:.2f} dBFS/Hz', flush=True)
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f'Ошибка калибровки: {exc}', file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
