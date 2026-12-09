# IQ capture and analysis with bladeRF

Survey reception 70–1000 MHz on a bladeRF 2.0 micro: full-sweep stitching, noise-floor
normalization, signal detection and a spectrum GUI.

Русская версия: [README_ru.md](README_ru.md). Capture format: [CAPTURE_SWEEP.md](CAPTURE_SWEEP.md).

## Why continuous sweep instead of a stepped scanner

A traditional stepped scanner tunes to one frequency, records a chunk, then moves to the next
— it spends most of its time repositioning and misses any signal that appears between steps.

This tool captures the entire 70–1000 MHz band in one continuous pass: the SDR steps through
17 overlapping 56 MHz chunks back-to-back, each recorded as raw IQ, then stitched into a
single consistent picture taken within seconds. No dead time, no missed bursts between steps.

Multiple passes can be accumulated in the viewer: each sweep is drawn on top of the previous
ones, so signal drift, intermittent transmissions and noise-floor variation become visible
across time — something a single-pass scanner cannot show.

| | SDRline | SDR (fast) | SDR (thorough) |
|---|---|---|---|
| **Scanning type** | Wideband panoramic sweep | Standard stepped scanning | Standard stepped scanning |
| **Dwell per step** | — | 0.5 s | 3 s |
| **Time per chunk** | ~840 ms (50 MHz) | — | — |
| Bandwidth | 70–1000 MHz | 70–1000 MHz | 70–1000 MHz |
| Сhunk / Step | 50 MHz | 25 kHz | 25 kHz |
| Сhunks / Steps | 17 | 37 200 | 37 200 |
| **Full pass time** | **~14 seconds** | **~5 hours** | **~31 hours** |
| Passes per hour | ~257 | 0.2 | 0.03 |
| Missed short signals | no | very likely | very likely |
| Coherent snapshot | yes | no | no |

## Capture (C)

`capture_iq.c` records 17 segments (the first 70–126 MHz, the rest 50 MHz each up to 1000 MHz) and saves
the raw IQ, spectra, a combined spectrum for the GUI, and a manifest. Parameters live in `capture_iq.json`.

**Quick start** — connect bladeRF, then double-click or run from the project root:

```bat
capture_iq.bat
```

This checks the device, builds if needed, clears the swap folder, and starts capture.
Results land in `swap/` and `metadata/`.

Manual steps (PowerShell):

```powershell
.\sdrline\build.ps1              # compile capture_iq.exe (MSVC or Zig)
.\sdrline\build\capture_iq.exe  # run capture
```

A bladeRF USB driver and a compatible FPGA are required; the installer is
`tools/bladeRF-win-installer-2025.10.exe`. Build uses MSVC (x64 Native Tools) or a local Zig
(`python -m pip install --target tools/compiler ziglang`).

## Viewing (Python)

```powershell
python .\view_iq.py          # stitched spectrum of the latest full sweep
.\view_iq.bat                # same; first run creates .venv and installs dependencies
```

It picks the latest completed sweep from `metadata/*.manifest.jsonl` with its IQ in `swap`.
Useful flags:

- `--recompute` — recompute spectra from IQ (cache in `metadata/<sweep>.overlap_psd.npz`);
- `--manifest metadata\name.manifest.jsonl` — a specific sweep;
- `--raw-stitch` — hard stitching without transitions;
- `--file capture.sc16q11` — view a single file;
- `--no-gui --save spectrum.png` — save a PNG with no window.

At the seams the powers of neighbouring captures are blended with raised-cosine weights,
removing the step at 100/150/200 MHz, etc. The floor is a rolling median; there is no physical
calibration and no artificial flattening of the noise floor.

### Interface

<img src="PIC/02.png" width="800">

*Same sweep with signal fills turned on. Each detected signal is shaded between its peak and the rolling-median noise floor.*

<img src="PIC/01.png" width="800">

*Full sweep 70–1000 MHz. Triangle markers (▼) sit at each detected peak; vertical lines drop to the local noise floor. The signal table below lists every signal with its frequency, SNR, and bandwidth columns.*

The window is split into the spectrum (top) and the signal table (bottom); drag the divider,
the ratio is saved to `viewer_settings.json`. The spectrum shows markers, labels and fills.
Wheel over the spectrum zooms frequency, left-drag pans, double-click restores the full range.
Wheel/scrollbar over the table scrolls rows; clicking a row zooms to that frequency.
Table columns: frequency (MHz), SNR (dB), signal width (kHz).

### Settings panel and signatures (right side)

All detection, display and font parameters are edited in the right panel, applied live and
saved to JSON; a "Reset to defaults" button is included.

Per-range signatures: define a frequency band and the conditions of a "matching" signal
(peak above floor, width, level across the width, upper bound). Matching signals are green
(marker, line, fill, table); signals inside a range that fail are grey; signals outside all
ranges are green. Each range paints a coloured, labelled band at the top of the spectrum.
Ranges and signatures are edited in a separate window (name/frequencies, parameters, colour,
a preview of the signal shape) with a dropdown of templates (built-in + your own).

<img src="PIC/05.png" width="800">

*FM band zoomed in with an FM signature range active (green band label at top). Accumulated sweeps are overlaid in different colours; signals matching the signature are filled and marked.*

<img src="PIC/04.png" height="435">

*Single signal close-up at 426.7 MHz. The hatched fill covers the area between the signal and the noise floor (orange line); the triangle marker sits at the peak.*

<img src="PIC/07.png" height="435">

<img src="PIC/07_1.png" height="600">

*Accumulation mode: four complete sweeps overlaid on the same signal (~103 MHz), each rendered in its own colour (1–4). Every sweep is a full 70–1000 MHz scan stitched from 17 consecutive 56 MHz chunks captured one after another — not a stepped tuner that dwells on one frequency. Each sweep is a snapshot of the entire band at that moment in time; subsequent sweeps are layered on top without erasing the previous ones, building up a picture of signal stability and drift over time. The dashed line is the median noise floor from the latest sweep.*

### Tuning chunks and overlap

Each full sweep is stitched from consecutive 56 MHz tuning chunks taken with a 48 MHz step, so
adjacent chunks share an 8 MHz RF overlap that is cross-faded to suppress filter-edge seams.
A strip just below the noise-floor line marks every chunk with its number and boundaries; the
overlap zones shared by neighbouring chunks are hatched.

<img src="PIC/08.png" width="800">

*Chunk strip under the spectrum: numbered tuning chunks (6–9) with their boundaries; the hatched bands are the 8 MHz RF overlap regions shared by adjacent chunks.*

## Detection

<img src="PIC/03.png" width="800">

*Zoomed view 400–460 MHz comparing three noise floor estimation methods: rolling median (default), Sigma Clipping + MAD, and AsLS. Signals at ~420–430 MHz are clearly resolved above each floor estimate.*

Runs on the full 1 kHz grid: median floor, then peaks with `SNR ≥ threshold` above it.
Adjacent peaks that never drop below the merge level count as one signal, marked at its centre.
Narrow false hits are rejected by a minimum width. The DC spike and narrowband images/spurs at
the seams are suppressed. Key parameters (`detection_threshold_db`, `merge_above_noise_db`,
`minimum_signal_width_khz`, `peak_min_prominence_db`, `peak_side_offset_khz`) are in
`viewer_settings.json` and the panel.

Tests: `python -m unittest discover -s tests -v`.

## File format

Binary SC16 Q11 with no header: `I0,Q0,I1,Q1,…`, signed little-endian `int16`, 4 bytes per
sample, normalization `/2048.0`. Each segment's settings go to manifest.jsonl.

## Hardware

bladeRF 2.0 micro, RX1, 61.44 MS/s (the max sample rate, not the analog bandwidth; 56 MHz
filter). Gain: 65 dB requested, clamped to the device maximum (60 dB), AGC off. The spectrum
axis is dBFS/Hz, no dBm calibration. bladeRF 1 does not support this sample rate.

## Libraries

`lib` holds the original Windows x64 files from the
[Nuand 2025.10 release](https://github.com/Nuand/bladeRF/releases/tag/2025.10)
(libbladeRF API 2.6.0), licenses in `lib/licenses`. `capture_iq.exe` uses libusb 1.0.30 from
`lib/usb-fast` (RAW_IO against WinUSB stream losses).
Docs: [receiver](https://www.nuand.com/bladerf-2-0-micro/),
[libbladeRF API](https://www.nuand.com/libbladeRF-doc/).
