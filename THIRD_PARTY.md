# Other people's work

The Windows download has the full licence texts in its `licenses` folder (`tools/build_exe.py` collects them); those of the
firmware are also in [firmware/licenses](firmware/licenses).

## Not under the MIT licence

The Spotify name and logo (melopee/assets/spotify_logo.png) are trademarks of
Spotify AB and not covered by this licence.

The Melopee logo (melopee/assets/logo.png, melopee/assets/lockup.png,
docs/melopee-on-dark.svg, docs/melopee-on-light.svg, and icons made from them)
is not covered by this licence either. Copyright (c) 2026 timipiksna2, all
rights reserved. Use a logo of your own for a changed version.

## Used in Melopee and Pepinot

| Used for | Project | Licence |
|---|---|---|
| Idea, keyboard, first software | [FlowPlaylist](https://github.com/KnedlOF/FlowPlaylist-Driver), [Spotify-keyboard-arduino](https://github.com/KnedlOF/Spotify-keyboard-arduino) by KnedlOF | MIT |
| Typeface | [Lexend](https://github.com/googlefonts/lexend) | SIL OFL 1.1 |
| Song names, covers, logo | [Spotify](https://developer.spotify.com/documentation/design) | Spotify's Developer Terms; not covered by this project's licence |

**App**

| Project | Licence |
|---|---|
| Python, Tcl/Tk | PSF, Tcl/Tk licence |
| In Python: OpenSSL, libffi, bzip2, xz, zlib, expat, libmpdec | see [Python's licences](https://docs.python.org/3/license.html) |
| CustomTkinter, darkdetect | MIT, BSD-3-Clause |
| Roboto (typeface that comes with CustomTkinter) | Apache-2.0: the text is in `requests.txt` |
| Pillow | MIT-CMU |
| Spotipy, requests, urllib3, certifi, idna, charset-normalizer, redis | MIT, Apache-2.0, MIT, MPL-2.0 ([source](https://github.com/certifi/python-certifi)), BSD-3-Clause, MIT, MIT |
| pystray | LGPL-3.0: its source is on [GitHub](https://github.com/moses-palmer/pystray), and `tools/build_exe.py` makes the `.exe` again with a changed version |
| pycaw, comtypes, psutil | MIT, MIT, BSD-3-Clause |
| SoundCard, cffi, pycparser | BSD-3-Clause, MIT-0, BSD-3-Clause |
| hidapi | BSD-3-Clause |
| NumPy, and in it OpenBLAS, LAPACK and GCC's runtime | BSD-3-Clause, the others see `numpy.txt` |
| packaging, six | Apache-2.0 or BSD-2-Clause, MIT |
| PyInstaller (makes the `.exe`) | GPL-2.0 with an exception for the programs made with it |

**Firmware**

| Project | Licence |
|---|---|
| [arduino-pico](https://github.com/earlephilhower/arduino-pico) core, with ArduinoCore-API | LGPL-2.1 ([text](firmware/licenses/arduino-pico.txt)); `Pepinot.uf2` can be rebuilt from the source here |
| littlefs and uzlib, in the core's start code | BSD-3-Clause ([text](firmware/licenses/littlefs.txt)), zlib ([text](firmware/licenses/uzlib.txt)) |
| Raspberry Pi Pico SDK | BSD-3-Clause ([text](firmware/licenses/pico-sdk.txt)) |
| newlib 4.6.0 (C library) | BSD-style licences ([text](firmware/licenses/newlib.txt)) |
| TinyUSB, Adafruit TinyUSB Library | MIT ([text](firmware/licenses/tinyusb.txt)) |
| Adafruit NeoPixel | LGPL-3.0 ([text](firmware/licenses/neopixel.txt)) |
| U8g2 | BSD-2-Clause ([text](firmware/licenses/u8g2.txt)); its Helvetica fonts are copyright Adobe Systems and Digital Equipment Corporation, the others are public domain |
