from dataclasses import replace
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from sdrline.nf_calibration import apply_calibration, apply_matching_calibration, noise_profile, save_calibration
from sweep_spectrum import SweepSpectrum


def example_sweep():
    step = 100_000
    header = dict(start_hz=70_000_000, stop_hz=90_000_000, sample_rate_hz=61_400_000,
                  analog_bandwidth_hz=56_000_000, fft_size=65536, fft_hop=32768,
                  grid_hz=step, window='periodic_hann', psd_unit='dBFS/Hz',
                  device_serial='receiver-1', rx_channel_index=0)
    segments = tuple(dict(start_hz=70_000_000+i*10_000_000,
                          stop_hz=80_000_000+i*10_000_000,
                          center_hz=75_000_000+i*10_000_000, gain_db=30) for i in range(2))
    frequency = (header['start_hz'] + (np.arange(200) + .5)*step)/1e6
    power = -100 + 4*np.cos(np.arange(200)*2*np.pi/100)
    power[33] += 25
    return SweepSpectrum(frequency, power, step, (slice(0, 100), slice(100, 200)),
                         Path('example.manifest.jsonl'), header, segments)


class NoiseCalibrationTests(unittest.TestCase):
    def test_saved_profile_corrects_spectrum_without_removing_narrow_signal(self):
        sweep = example_sweep()
        original = sweep.power_db.copy()
        profile = noise_profile(sweep)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'calibration.npz'
            reference = save_calibration(sweep, path)
            apply_calibration(sweep, path)
            np.testing.assert_allclose(sweep.power_db, original + reference - profile, atol=1e-5)
            self.assertGreater(sweep.power_db[33] - np.mean(sweep.power_db[30:33]), 20)

    def test_refuses_changed_gain_and_does_not_modify_spectrum(self):
        sweep = example_sweep()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'calibration.npz'
            save_calibration(sweep, path)
            rows = list(sweep.segments)
            rows[0] = {**rows[0], 'gain_db': 24}
            changed = replace(sweep, segments=tuple(rows), power_db=sweep.power_db.copy())
            original = changed.power_db.copy()
            with self.assertRaisesRegex(ValueError, 'усилению'):
                apply_calibration(changed, path)
            np.testing.assert_array_equal(changed.power_db, original)

    def test_refuses_other_device_or_overlapping_layout(self):
        sweep = example_sweep()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'calibration.npz'
            save_calibration(sweep, path)
            with self.assertRaises(ValueError):
                apply_calibration(replace(sweep, header={**sweep.header, 'device_serial': 'other'}), path)
            with self.assertRaises(ValueError):
                save_calibration(replace(sweep, blended=True), path)

    def test_three_passes_reject_interference_in_one_pass(self):
        sweep = example_sweep()
        baseline = np.full(200, -100.0)
        contaminated = baseline.copy()
        contaminated[50:70] += 8
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'calibration.npz'
            with patch('nf_calibration.noise_profile', side_effect=[baseline, contaminated, baseline]):
                save_calibration(sweep, path, additional_spectra=(sweep, sweep))
            with np.load(path, allow_pickle=False) as data:
                np.testing.assert_array_equal(data['noise_db'], baseline)

    def test_calibration_bank_selects_matching_gain_after_recalibration(self):
        sweep = example_sweep()
        changed_rows = tuple({**row, 'gain_db': 24} for row in sweep.segments)
        other = replace(sweep, segments=changed_rows, power_db=sweep.power_db.copy())
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            primary, bank = root / 'calibration.npz', root / 'profiles'
            with patch('nf_calibration.CALIBRATION_FILE', primary), \
                    patch('nf_calibration.CALIBRATION_DIRECTORY', bank):
                save_calibration(sweep, primary)
                save_calibration(other, primary)
                self.assertEqual(len(list(bank.glob('*.npz'))), 2)
                before = sweep.power_db.copy()
                used = apply_matching_calibration(sweep)
                self.assertEqual(used.parent, bank)
                self.assertFalse(np.array_equal(sweep.power_db, before))
                self.assertEqual(apply_matching_calibration(other), primary)

    def test_no_matching_calibration_does_not_modify_spectrum(self):
        sweep = example_sweep()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            before = sweep.power_db.copy()
            with self.assertRaisesRegex(ValueError, 'Нет подходящей'):
                apply_matching_calibration(sweep, root / 'missing.npz', root / 'profiles')
            np.testing.assert_array_equal(sweep.power_db, before)

    def test_recalibration_preserves_previous_profile_for_same_gain(self):
        sweep = example_sweep()
        changed = replace(sweep, power_db=sweep.power_db + 2)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            primary, bank = root / 'calibration.npz', root / 'profiles'
            with patch('nf_calibration.CALIBRATION_FILE', primary), \
                    patch('nf_calibration.CALIBRATION_DIRECTORY', bank):
                save_calibration(sweep, primary)
                before = primary.read_bytes()
                save_calibration(changed, primary)
                profiles = list(bank.glob('*.npz'))
                self.assertEqual(len(profiles), 2)
                self.assertIn(before, [p.read_bytes() for p in profiles])

    def test_damaged_primary_falls_back_to_matching_archive(self):
        sweep = example_sweep()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            primary, bank = root / 'calibration.npz', root / 'profiles'
            with patch('nf_calibration.CALIBRATION_FILE', primary), \
                    patch('nf_calibration.CALIBRATION_DIRECTORY', bank):
                save_calibration(sweep, primary)
                primary.write_bytes(b'not a calibration')
                self.assertEqual(apply_matching_calibration(sweep).parent, bank)

    def test_failed_multi_pass_does_not_replace_existing_calibration(self):
        sweep = example_sweep()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'calibration.npz'
            save_calibration(sweep, path)
            before = path.read_bytes()
            changed = replace(sweep, header={**sweep.header, 'device_serial': 'other'})
            with self.assertRaisesRegex(ValueError, 'Предыдущая'):
                save_calibration(sweep, path, additional_spectra=(changed, sweep))
            self.assertEqual(path.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
