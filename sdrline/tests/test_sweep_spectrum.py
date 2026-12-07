import json
from pathlib import Path
import tempfile
import unittest
import numpy as np
from sweep_spectrum import load_sweep, select_sweep, blend_overlaps, overlap_windows
from spectrum_display import envelope_indices


class SweepSpectrumTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.data = self.root/'swap'
        self.meta = self.root/'metadata'
        self.data.mkdir();self.meta.mkdir()
        self.header = dict(type='sweep',start_hz=70_000_000,stop_hz=70_008_000,
            planned_segments=2,sample_rate_hz=64_000,fft_size=64,fft_hop=32,grid_hz=1000,
            psd_dtype='float32_le',psd_unit='dBFS/Hz',data_directory=str(self.data))
        self.segments = []
        for i in range(2):
            low = 70_000_000+i*4000
            row = dict(type='segment',index=i+1,start_hz=low,stop_hz=low+4000,
                       center_hz=low+2000,samples=1024,psd_bins=4,iq_file=f'{i}.sc16q11',psd_file=f'{i}.psd.f32')
            n = np.arange(1024)
            phase = 2*np.pi*(1500 if i==0 else -1500)*n/64_000
            iq = np.column_stack((1024*np.cos(phase),1024*np.sin(phase))).round().astype('<i2')
            iq.tofile(self.data/row['iq_file'])
            np.array([-100,-99,-98,-97],dtype='<f4').tofile(self.data/row['psd_file'])
            self.segments.append(row)
        self.manifest = self.meta/'full.manifest.jsonl'
        self.write_manifest(self.manifest,self.segments)

    def write_manifest(self,path,segments,complete=True):
        summary=dict(type='summary',success=True,complete=complete,completed_segments=len(segments))
        path.write_text('\n'.join(json.dumps(x) for x in (self.header,*segments,summary)))

    def test_new_partial_and_unrelated_iq_do_not_mix_with_complete_sweep(self):
        self.write_manifest(self.meta/'partial.manifest.jsonl',self.segments[:1],False)
        (self.data/'unrelated.sc16q11').write_bytes(b'noise')
        sweep=load_sweep(self.data,self.meta,blend=False)
        self.assertEqual(sweep.manifest,self.manifest.resolve())
        np.testing.assert_allclose(sweep.frequency_mhz,70+(np.arange(8)+.5)*.001)
        np.testing.assert_array_equal(sweep.power_db,np.tile([-100,-99,-98,-97],2))
        self.assertAlmostEqual(np.diff(sweep.frequency_mhz)[3],.001)

    def test_missing_or_truncated_raw_is_rejected_even_if_psd_exists(self):
        (self.data/self.segments[0]['iq_file']).write_bytes(b'bad')
        with self.assertRaisesRegex(ValueError,'Wrong IQ size'):
            select_sweep(self.data,self.meta,self.manifest)

    def test_gap_between_segments_is_rejected(self):
        rows=[dict(row) for row in self.segments]
        rows[1]['start_hz']+=1000   # дыра: start выше края предыдущего сегмента
        self.write_manifest(self.manifest,rows)
        with self.assertRaisesRegex(ValueError,'Gap between segments'):
            load_sweep(self.data,self.meta,self.manifest)

    def test_overlapping_segments_are_blended_from_psd(self):
        # Сегмент 2 заходит на 1 бин в сегмент 1 (РЧ-перекрытие) — должно блендиться из PSD,
        # а не падать. Шаг < ширины в захвате даёт именно такие перекрывающиеся сегменты.
        rows=[dict(row) for row in self.segments]
        rows[1]['start_hz']=70_003_000           # перекрытие [70_003_000,70_004_000)
        rows[1]['stop_hz']=70_008_000
        rows[1]['psd_bins']=5
        np.array([-100,-99,-98,-97,-96],dtype='<f4').tofile(self.data/rows[1]['psd_file'])
        for row in rows: row.pop('iq_file',None)  # без IQ: только готовые PSD
        self.write_manifest(self.manifest,rows)
        sweep=load_sweep(self.data,self.meta,self.manifest)   # blend=True по умолчанию
        self.assertTrue(sweep.blended)
        self.assertEqual(len(sweep.power_db),8)               # общая сетка [start,stop)
        self.assertFalse(np.isnan(sweep.power_db).any())

    def test_iq_reconstruction_preserves_each_tunings_frequency_direction(self):
        sweep=load_sweep(self.data,self.meta,recompute=True,blend=False)
        self.assertEqual(np.argmax(sweep.power_db[:4]),3)
        self.assertEqual(np.argmax(sweep.power_db[4:]),0)
        for row in self.segments:(self.data/row['psd_file']).unlink()
        fallback=load_sweep(self.data,self.meta,blend=False)
        np.testing.assert_array_equal(fallback.power_db,sweep.power_db)

    def test_overlap_is_actual_shared_analogue_band_not_interpolation_across_a_gap(self):
        header = dict(sample_rate_hz=61_400_000,analog_bandwidth_hz=56_000_000,grid_hz=1000)
        rows = [dict(start_hz=100_000_000,stop_hz=150_000_000,center_hz=125_000_000),
                dict(start_hz=150_000_000,stop_hz=200_000_000,center_hz=175_000_000)]
        self.assertEqual(overlap_windows(header,rows),[(0,147_000_000,153_000_000)])
        header['analog_bandwidth_hz']=49_000_000
        self.assertEqual(overlap_windows(header,rows),[])

    def test_crossfade_uses_linear_power_and_retains_original_outside_overlap(self):
        frequencies = np.arange(0.,10.01,.01)
        original = np.where(frequencies<5,0.,10.)
        blended = original.copy()
        offsets = np.arange(-10.,10.01,.01)
        powers = np.stack([np.ones(len(offsets)),np.full(len(offsets),10.)])
        rows=[dict(center_hz=0.),dict(center_hz=0.)]
        blend_overlaps(frequencies,blended,offsets,powers,rows,[(0,4.,6.)])
        np.testing.assert_array_equal(blended[frequencies<4],original[frequencies<4])
        np.testing.assert_array_equal(blended[frequencies>=6],original[frequencies>=6])
        self.assertAlmostEqual(blended[500],10*np.log10(5.5))
        self.assertLess(np.max(np.abs(np.diff(blended))),.2)
        self.assertTrue(np.all((blended>=0)&(blended<=10)))

    def test_overlap_cache_is_invalidated_when_iq_changes(self):
        first=load_sweep(self.data,self.meta)
        second=load_sweep(self.data,self.meta)
        np.testing.assert_array_equal(first.power_db,second.power_db)
        raw=self.data/self.segments[0]['iq_file']
        raw.write_bytes(bytes(raw.stat().st_size))
        third=load_sweep(self.data,self.meta)
        self.assertFalse(np.array_equal(third.power_db,first.power_db))

    def test_overview_envelope_preserves_single_bin_peak_and_zoom_resolution(self):
        power=np.zeros(100_000);power[12345]=50;power[67890]=-100
        indices=envelope_indices(power,0,len(power),1000)
        self.assertIn(12345,indices);self.assertIn(67890,indices)
        self.assertTrue(np.all(np.diff(indices)>0))
        self.assertLess(len(indices),4000)
        np.testing.assert_array_equal(envelope_indices(power,12000,12500,1000),np.arange(12000,12500))

    def test_table_click_selects_the_visible_signal(self):
        import matplotlib.pyplot as plt
        from types import SimpleNamespace
        from signal_peaks import SignalPeak
        from signal_table import SignalTable
        figure = plt.figure()
        self.addCleanup(plt.close, figure)
        peak = SignalPeak(1, 70.1, -70, -80, 1, 1)
        table = SignalTable(figure, [peak])
        selected = []
        table.on_select = selected.append
        figure.canvas.draw()
        box = table.table.get_celld()[1, 0].get_window_extent(figure.canvas.get_renderer())
        table._on_click(SimpleNamespace(inaxes=table.axes, button=1,
                                       x=(box.x0+box.x1)/2, y=(box.y0+box.y1)/2))
        self.assertEqual(selected, [peak])

    def test_detail_display_preserves_power_scale_during_horizontal_zoom(self):
        import matplotlib.pyplot as plt
        from spectrum_display import SpectrumDisplay
        figure, axes = plt.subplots()
        self.addCleanup(plt.close, figure)
        frequency = np.arange(1000, dtype=float)
        power = np.zeros(1000);power[123] = 40
        axes.set_xlim(0, 999)
        display = SpectrumDisplay(axes, frequency, power, np.zeros(1000))
        original = axes.get_ylim()
        axes.set_xlim(100, 150)
        self.assertEqual(axes.get_ylim(), original)
        self.assertIn(123, display.spectrum_line.get_xdata())

    def test_dc_spike_is_blanked_by_interpolation(self):
        from sweep_spectrum import blank_dc_spike
        start, grid, center = 70_000_000, 1000, 70_005_500  # центр -> бин 5
        psd = np.full(11, -100.0, dtype=np.float32)
        psd[4:7] = 30.0  # DC-спайк на центре ±1 бин
        blank_dc_spike(psd, start, grid, center)  # guard=2 -> бины 3..7
        self.assertTrue(np.allclose(psd, -100.0))  # спайк срезан до уровня соседей

    def test_dc_blank_skips_when_center_touches_segment_edge(self):
        from sweep_spectrum import blank_dc_spike
        psd = np.array([5., 5., 5., 5.], dtype=np.float32)  # центр -> бин 2, guard упирается в край
        before = psd.copy()
        blank_dc_spike(psd, 70_000_000, 1000, 70_002_000)
        np.testing.assert_array_equal(psd, before)  # без надёжных соседей не трогаем

    def test_overlap_rejects_narrowband_spur_but_keeps_broadband_gain_step(self):
        offsets = np.arange(-10000., 10000.01, 10.)
        floor0, floor1 = np.full(len(offsets), 1.0), np.full(len(offsets), 10.0)  # ступенька 10 дБ
        spur = 1000.0 * np.exp(-0.5 * ((offsets - 5000) / 30.0) ** 2)  # узкий спур только в сегменте 0
        # Реальный сигнал на РЧ 104500: в сегменте 0 это offset 4500, в сегменте 1 — offset -5500,
        # с ОДИНАКОВОЙ амплитудой (так и выглядит настоящий сигнал в обоих тюнингах).
        real0 = 1000.0 * np.exp(-0.5 * ((offsets - 4500) / 30.0) ** 2)
        real1 = 1000.0 * np.exp(-0.5 * ((offsets + 5500) / 30.0) ** 2)
        powers = np.stack([floor0 + spur + real0, floor1 + real1])
        rows = [dict(center_hz=100_000.), dict(center_hz=110_000.)]  # шов на 105000
        freq = np.arange(100_000., 110_000.01, 100.)
        blended = np.zeros(len(freq))
        blend_overlaps(freq, blended, offsets, powers, rows, [(0, 104_000., 106_000.)])
        i_spur = int(np.searchsorted(freq, 105_000.))   # РЧ спура сегмента 0
        i_real = int(np.searchsorted(freq, 104_500.))   # реальный сигнал в обоих
        i_floor = int(np.searchsorted(freq, 105_500.))  # чистая полка в перекрытии
        self.assertLess(blended[i_spur], 15.0)           # спур подавлен к полке другого куска (~10 дБ)
        self.assertGreater(blended[i_real], 25.0)        # реальный сигнал сохранён (~30 дБ)
        self.assertGreater(blended[i_floor], 5.0)        # полка не провалена ступенькой

if __name__=='__main__':unittest.main()
