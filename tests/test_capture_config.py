"""Offline integration checks for the built C executable's JSON configuration."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
EXE = ROOT / 'build' / 'capture_iq.exe'

@unittest.skipUnless(EXE.exists(), 'Run build.ps1 first')
class CaptureConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'settings.json'
        self.settings = json.loads((ROOT / 'capture_iq.json').read_text(encoding='utf-8-sig'))

    def run_config(self, settings=None, raw=None, mode='--plan'):
        self.path.write_text(raw if raw is not None else json.dumps(settings or self.settings), encoding='utf-8')
        return subprocess.run([str(EXE), '--config', str(self.path), mode], capture_output=True, text=True, timeout=5)

    def test_default_search_ignores_working_directory(self):
        result = subprocess.run([str(EXE), '--plan'], cwd=self.temp.name, capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(str(ROOT / 'capture_iq.json'), result.stderr)
        settings = json.loads((ROOT / 'capture_iq.json').read_text(encoding='utf-8-sig'))
        remaining = max(0, settings['stop_frequency_hz'] - settings['start_frequency_hz']
                        - settings['first_segment_width_hz'])
        expected = 1 + (remaining + settings['segment_width_hz'] - 1) // settings['segment_width_hz']
        self.assertIn(f'Segments={expected} ', result.stdout)

    def test_json_changes_frequency_plan_without_rebuild(self):
        self.settings.update(start_frequency_hz=100_000_000, stop_frequency_hz=200_000_000,
                             first_segment_width_hz=50_000_000, segment_width_hz=25_000_000,
                             sample_rate_hz=61_400_000, analog_bandwidth_hz=56_000_000)
        result = self.run_config()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('[100.000000, 150.000000)', result.stdout)
        self.assertIn('[175.000000, 200.000000)', result.stdout)
        self.assertIn('Segments=3', result.stdout)
        result = self.run_config(mode='--self-test')
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_strict_types_ranges_and_names(self):
        changes = [
            ('sample_rate_hz', 0), ('sample_rate_hz', -1), ('sample_rate_hz', 61_400_000.5),
            ('sample_rate_hz', '61400000'), ('sample_rate_hz', 4_294_967_296),
            ('fft_size', 65535), ('fft_hop_samples', 0), ('spectrum_grid_hz', 0),
            ('first_segment_width_hz', 0), ('segment_width_hz', 0),
            ('start_frequency_hz', 10), ('stop_frequency_hz', 6_000_000_001),
            ('save_raw_iq', 'true'), ('enable_usb_raw_io', 1),
            ('rx_channel_index', 1), ('gain_mode', 'automatic'),
            ('sample_format', 'SC16_Q11'), ('output_directory_prefix', '../oops'),
            ('output_root_directory', None), ('capture_max_attempts', 0),
            ('stream_buffer_samples', 123), ('unknown_option', 1),
        ]
        for key, value in changes:
            with self.subTest(key=key, value=value):
                config = {**self.settings, key: value}
                result = self.run_config(config)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('ERROR config', result.stderr)
                self.assertNotIn('Open device', result.stderr)

    def test_missing_duplicate_and_invalid_json(self):
        config = dict(self.settings)
        del config['capture_duration_ms']
        result = self.run_config(config)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('capture_duration_ms', result.stderr)
        self.assertIn('missing', result.stderr)
        raw = json.dumps(self.settings)
        result = self.run_config(raw=raw[:-1] + ',"sample_rate_hz":61400000}')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('duplicate', result.stderr)
        for raw in ('{', json.dumps(self.settings)+' trailing', '[]', '{"x":NaN}'):
            with self.subTest(raw=raw[:20]):
                result = self.run_config(raw=raw)
                self.assertNotEqual(result.returncode, 0)

    def test_utf8_bom_and_escaped_windows_path(self):
        result = self.run_config(raw='\ufeff' + json.dumps(self.settings))
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_missing_explicit_config(self):
        result = subprocess.run([str(EXE), '--config', str(self.path), '--plan'], capture_output=True, text=True, timeout=5)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('cannot open config', result.stderr)

if __name__ == '__main__':
    unittest.main()
