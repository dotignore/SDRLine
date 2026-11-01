# libusb 1.0.30 x64 for the capture application

This is the unmodified VS2019/MS64/dll/libusb-1.0.dll from the official release:
https://github.com/libusb/libusb/releases/tag/v1.0.30

Archive:
https://github.com/libusb/libusb/releases/download/v1.0.30/libusb-1.0.30.7z
SHA256 (verified against the GitHub release asset digest):
7FB1DFEC805B97983763D7D0AE244320DA12ADD1003D4249C96CC4D586398C79

DLL SHA256:
E0CB1D0E8C20AE55C4E2F944D3136A2766EDE61A16551CC7562EAEDAE4BC13BC

License: LGPL 2.1 or later; see COPYING and the official source release:
https://github.com/libusb/libusb/archive/refs/tags/v1.0.30.tar.gz

Version 1.0.30 adds the WinUSB RAW_IO endpoint APIs. capture_iq.c obtains
libbladeRF's public backend handle and enables RAW_IO on RX endpoint 0x81,
checking the maximum transfer size first. This avoids the default WinUSB
bulk-request serialization that caused capture overruns on the tested host.
The code detects unavailable APIs/backends and reports that RAW_IO is unavailable.

build.ps1 places this DLL beside build/capture_iq.exe. The vendor library at
lib/libusb-1.0.dll remains unchanged for other integrations. No driver or firmware
is installed or flashed. To disable RAW_IO set enable_usb_raw_io=false in C.
