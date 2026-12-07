import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
import tempfile
import unittest
from unittest.mock import patch

import sdrline.nf_calibration_iq as workflow
from sdrline.nf_calibration import apply_matching_calibration, save_calibration
from test_nf_calibration import example_sweep


class CalibrationWorkflowTests(unittest.TestCase):
    def run_workflow(self, root, captured, measured):
        (root / 'capture_iq.json').write_text(json.dumps({
            'output_root_directory': str(root / 'data'), 'rx_gain_db': 65,
        }), encoding='utf-8')
        seen = []

        def capture(args, **kwargs):
            config = Path(args[2])
            seen.append(json.loads(config.read_text(encoding='utf-8'))['rx_gain_db'])
            metadata = config.parent / 'metadata'
            metadata.mkdir()
            (metadata / 'test.manifest.jsonl').touch()
            return SimpleNamespace(returncode=0)

        primary = root / 'nf_calibration.npz'
        bank = root / 'bank'
        with patch.object(workflow, 'ROOT', root), \
             patch.object(workflow, 'select_sweep', return_value=(Path('last.manifest.jsonl'), root, captured.header, captured.segments)), \
             patch.object(workflow.subprocess, 'run', side_effect=capture), \
             patch.object(workflow, 'load_sweep', return_value=measured), \
             patch.object(workflow, 'save_calibration', side_effect=lambda sweep, additional_spectra: save_calibration(sweep, primary, additional_spectra=additional_spectra)):
            result = workflow.main()
        return result, seen, primary, bank

    def test_uses_recorded_gain_and_saves_matching_calibration(self):
        captured = example_sweep()
        with tempfile.TemporaryDirectory() as folder:
            result, gains, primary, bank = self.run_workflow(Path(folder), captured, example_sweep())
            self.assertEqual(result, 0)
            self.assertEqual(gains, [30, 30, 30])
            self.assertEqual(apply_matching_calibration(captured, primary, bank), primary)

    def test_mismatched_receiver_does_not_save_profile(self):
        captured = example_sweep()
        measured = replace(example_sweep(), header={**captured.header, 'device_serial': 'other'})
        with tempfile.TemporaryDirectory() as folder:
            result, gains, primary, _ = self.run_workflow(Path(folder), captured, measured)
            self.assertEqual(result, 1)
            self.assertEqual(gains, [30])
            self.assertFalse(primary.exists())


if __name__ == '__main__':
    unittest.main()
