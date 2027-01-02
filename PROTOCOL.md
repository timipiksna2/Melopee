# Melopee / Pepinot: hardware and USB HID protocol

It grew out of the protocol of KnedlOF's Spotify-keyboard-arduino, and stays compatible with it.

## Hardware
- MCU: Seeed XIAO RP2040 (pin names D1…D10, A0), Adafruit TinyUSB stack.
- USB: VID `0x239A`, PID `0xCAFE`, composite: CDC serial (a COM port without data; opening it at 1200 baud restarts the board in boot mode, which is how the app updates it) + vendor HID on interface `MI_02`, HID name "Pepinot".
- Display: SSD1306 128×32 over I²C (U8g2).
- Inputs: 6 buttons (active high, `INPUT_PULLDOWN`, polled, 8 ms debounce) and 1 potentiometer for volume.
- Lights: 6 WS2812-type LEDs (GRB) on D7, in key order. The green lights of the older keyboard only have a switch.

| Pin | Function | Input report byte |
|---|---|---|
| D1 | Like | 0 |
| D2 | Recommend / multifunction | 1 |
| D3 | Playlist | 2 |
| D10 | Previous | 3 |
| D9 | Pause | 4 |
| D8 | Next | 5 |
| A0 | Volume pot | 6 |

## Host → keyboard (output report, 64 bytes + report ID 0)
First payload byte is an ASCII command, the rest is a UTF-8 string (zero padded).

| Cmd | Action |
|---|---|
| `'1'` | Request: keyboard replies at once with an input report (used on connect to get the volume) |
| `'2'` | Set artist line (scrolls if wider than the screen; the font depends on the progress layout) |
| `'3'` | Set song title line (the same) |
| `'4'` | Notification, shown for 2.5 s: one big line if it fits, else two smaller ones |
| `'5'` | Lights: `Rainbow` or a colour like `#1DB954` |
| `'6'` | Light brightness `0`–`100` as text |
| `'7'` | **Acknowledgement** `request finnished` (sic). Send it after every input report. Pepinot waits for it for at most 300 ms before the next report; the original firmware waits for ever. |
| `'8'` | **Firmware v2 and later:** per-key colours, `#RRGGBB,#RRGGBB,…` in key order (like, multi, playlist, prev, pause, next) |
| `'P'` | **Firmware v4:** song progress `pos_ms,len_ms,playing` (1/0). The keyboard keeps counting while playing; the app corrects it on every poll. |
| `'S'` | **Firmware v4:** progress bar style `style,flags`: 0 off, 1 hairline, 2 framed bar, 3 times + bar, 4 dotted track. Flags: bit0 = times layout alternates with the artist; v5: bit1 hide elapsed, bit2 hide right-hand time, bit3 right-hand time = whole length instead of -remaining. Stored on the keyboard. |
| `'C'` | **Firmware v3:** knob calibration `lo,mid,hi`, raw 12-bit readings at fully down / middle / fully up (`0,0,0` = default). Stored on the keyboard. |

The app offers the newest firmware on GitHub, also to people with an older app. So a new firmware must keep working with older apps: add commands, never change what an existing one means.

Firmware v8 (its version is shown as v0.8.0-alpha; the number in the report is the 8): `'I'` a line of the song as a **picture**, for scripts the fonts don't have. Binary: line (0 artist, 1 title), width u16 (up to 768), height (title up to 16, artist up to 12), offset u16, then up to 57 bytes of the picture (rows from the top, each a whole number of bytes, leftmost pixel in the lowest bit; little endian). It shows once all parts came in order, until the next `'2'` / `'3'` for that line. The middle 3 % of the knob's way all count as 50.

Firmware v9 (v0.9.0-alpha): only the middle 1 % of the knob's way counts as 50.

Firmware v7: `'T'` clock `secs,h24` (seconds since local midnight, 1 = 24-hour), also the app's heartbeat (sent every 10 s); `'D'` screen `0` song / `1` clock / `2` off (pop-ups still show); `'L'` light level `0`–`100` % on top of the brightness, not saved, faded in ~1 s; `'Q'` the app is closing. With no command for 25 s the keyboard shows the clock (or "Pepinot") + "App not running" and dims the lights to 25 %; after 30 min it switches screen and lights off. Hardware watchdog (8 s). Input byte 25 = 1 when the last restart came from the watchdog.

Firmware v6: input bytes 12–24 carry **usage statistics**: 12 = busy % of the last second (time spent on commands, lights and drawing), 13–14 = free heap KB, 15–16 = total heap KB, 17 = chip temperature °C (signed), 18–21 = uptime in seconds, 22–23 = main-loop passes per second / 1000, 24 = CPU clock MHz (all little endian). Send `'1'` to get a fresh report.

Firmware v3: input byte 6 is the *calibrated* volume, and **bytes 10–11 = raw 12-bit knob reading** (little endian). Settings are written to flash only when they differ from what is stored.

Firmware v2 also fills **input report byte 8 = firmware version** (0 on the original firmware) and **byte 9 = number of key LEDs**. The app uses byte 8 to decide whether to send `'8'` and whether Cyrillic can go to the display unconverted. LEDs: 6 × WS2812-type (GRB) on **D7**.

## Keyboard → host (input report, 64 bytes)
| Byte | Meaning |
|---|---|
| 0–5 | Button levels (1 = held, 0 = released) in the order above. A report is sent on every press **and** release. |
| 6 | Volume 0–100 (calibrated, low-pass filtered, read every 5 ms) |
| 7 | 1 = the volume isn't the one of the last report |
| 8 | Firmware version (0 = the original firmware) |
| 9 | Number of key LEDs |
| 10–11 | Raw 12-bit knob reading |
| 12 | Busy % of the last second |
| 13–14, 15–16 | Free and total heap in KB |
| 17 | Chip temperature in °C, signed |
| 18–21 | Uptime in seconds |
| 22–23 | Main-loop passes per second / 1000 |
| 24 | CPU clock in MHz |
| 25 | 1 = restarted by the watchdog |
| 26–63 | Unused (0) |

Numbers of more than one byte are little endian.

When the volume changes, the display shows a volume bar for 1 s instead of the song.

## The original firmware

A keyboard with KnedlOF's own firmware reports version 0 in byte 8 and knows `'1'` to `'7'` (`'5'` and `'6'` only with RGB
lights). A program that talks to it should know (none of this is true of Pepinot):
- Without `'7'` after every report the buttons go dead after the first press.
- The buttons aren't debounced, so a press can come twice. A report is also sent when the knob *stops* moving.
- Notifications wrap badly: keep them to about 14 characters, or one short word followed by about 14 characters.
