# Melopee

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/melopee-on-dark.svg">
  <img alt="Melopee" src="docs/melopee-on-light.svg" width="360">
</picture>

Desk keys for Spotify: a Windows app for a small USB keyboard with six keys, a volume knob, a 128×32 screen and
a light under every key. The keyboard's firmware is called **Pepinot** and is in this repository too.

![The app's four tabs](docs/app.png)

> Alpha: it works every day on the author's desk, but expect rough edges.
> Melopee is an independent project, not made, sponsored or endorsed by Spotify.

## What it does

- **Keys:** Like, Previous, Play/Pause, Next, add the song to a playlist, and one of your choice (play a playlist,
  shuffle or repeat). The knob sets Windows' volume or Spotify's.
- **Screen:** song, artist and progress in five layouts; short messages such as "Liked"; a clock when nothing plays.
- **Lights:** rainbow, one colour, a colour per key, fireplace, or moving with the music. Effects for key presses and
  for music starting or pausing.
- **Rest and night hours:** dims or switches off by itself.
- Stays in the system tray. The playback keys keep working through Windows when Spotify can't be reached.

![The keyboard's screen](docs/screen.png)

## Install

**Did you use the keyboard's original driver?** Uninstall **FlowPlaylist** first (Windows *Settings → Apps → Installed
apps*) and restart the PC. It starts hidden with Windows, and with both running every key is answered twice: "Could not
like" before "Liked", or a song that pauses and plays again.

You need 64-bit Windows 10 or 11, the keyboard, and **Spotify Premium**: the Spotify app that you make in step 2 only
works if its owner has it.

1. Download `Melopee-…-windows.zip` from **Releases**, extract the whole folder, and start `Melopee.exe` in it.
   The program isn't signed, so Windows may say "Windows protected your PC". *More info → Run anyway* starts it.
   If *Smart App Control* blocks it (it is on in some Windows 11 PCs), Windows has no exception for a single program.
   In that case, or if you'd rather not, run it from source (below).
2. Make your own free Spotify app. Melopee has no shared one, so nobody else sits between you and Spotify.
   - Open <https://developer.spotify.com/dashboard> and log in with your Spotify account.
   - Press **Create app**. *App name* and *App description* can be anything (but don't start the name with "Spot").
     Ready to paste: `My desk keys` and `Shows and controls my music from the small keyboard on my desk.`
   - Add this *Redirect URI*, exactly like that (`localhost` doesn't work): `http://127.0.0.1:8888/callback`.
     If it asks which API you use, choose *Web API*.
   - Accept the developer terms and press **Save**.
   - Copy the **Client ID** from your new app's page. The client secret isn't needed; never share it.
   - If you already have such an app, you can use it: add the address above to its Redirect URIs, and copy its Client ID.

   Melopee has these steps too (*Step by step* in the account card), with buttons that copy all three texts.
3. Paste the Client ID into Melopee and press **Connect**. Your browser opens: log in if it asks, then press **Agree**.
   Back in Melopee, choose your playlists on the *Buttons* tab.

**Updates:** when there is a newer Melopee, *Update to v…* shows at the bottom right of the window. Click it, press
**Update**, and Melopee downloads the new version, checks it, and starts again with it. Your settings and login stay. You
can also press **Look for updates** in the settings, or right-click the tray icon.
Versions up to v0.30.0-alpha can't do this yet: download the new one by hand once, and extract it over the old folder
after quitting Melopee.

At the first start Melopee asks which keyboard you have: with RGB lights, or the older one with green lights. You can
change that later in the settings, behind the gear above the tabs.

<img alt="First start" src="docs/connect.png" width="380"> <img alt="Settings" src="docs/settings.png" width="380">

If the browser shows *Invalid redirect URI*, the address in your Spotify app isn't exactly the one above: correct it
there and connect again. Someone else should make their own Spotify app; to share yours, add them under *User
Management* on its page (at most five people).

The **Guide** button in the app explains every setting. Under *About* are the terms of use and the privacy notes
(also in [ABOUT.md](ABOUT.md)): no server of its own and no analytics. Your settings and login stay on your PC; Melopee
talks only to Spotify and, for updates, to GitHub.

Spotify ends every login six months after it was made. Melopee then says that the login has expired: press **Connect**
again. The window can be used without a mouse (Tab, arrow keys, space and Return), but screen readers can't read it:
CustomTkinter, which draws it, doesn't tell them anything.

## Uninstall

1. If you want the keyboard's original software back, restore it first: settings → *Keyboard software* → *Update or
   restore*. Its only backup is in the folder that step 3 deletes.
2. Switch off **Start with Windows** in the settings, and quit Melopee: right-click the tray icon → *Quit*.
3. Delete the folder with the program and `%APPDATA%\Melopee` (settings, login, backups and log).
4. Remove its access to your account at <https://www.spotify.com/account/apps>.

## The keyboard

A Seeed XIAO RP2040 with:

| Part | Pin |
|---|---|
| Keys (to 3.3 V): Like, Multifunction, Playlist | D1, D2, D3 |
| Keys: Previous, Play/Pause, Next | D10, D9, D8 |
| Volume knob (potentiometer) | A0 |
| Screen: SSD1306 128×32, I²C | SDA D4, SCL D5 |
| 6 × WS2812-type LEDs, in key order | D7 |

There is also an older version of the keyboard with plain green lights. They are always on (it has a switch for them),
so nothing in the app or in Pepinot can change them; everything else is the same. Pepinot hasn't been tried on that
one yet.

The board and the original idea are KnedlOF's: see
[Spotify-keyboard-arduino](https://github.com/KnedlOF/Spotify-keyboard-arduino).

### Put Pepinot on it

Open the settings (the gear above the tabs), press **Update or restore** next to *Keyboard software*, then **Update**. Melopee first saves what is on the keyboard, then puts
Pepinot on it; that takes about half a minute. The window looks for the newest Pepinot in this project's
[releases](https://github.com/timipiksna2/Melopee/releases); offline it uses the one that comes with the app. In the same window you can go back to a backup. The backups are in
`%APPDATA%\Melopee\backups`. If the volume knob is off afterwards, press **Calibrate** in the settings.

If the keyboard doesn't go into update mode by itself: hold **B** on the XIAO, tap **R**, let go of **B**, and press the
button again.

By hand, without a backup: in that mode a drive called **RPI-RP2** appears. Copy `Pepinot.uf2` (in the download) onto it.

How the backup works: [firmware/backup_helper](firmware/backup_helper) is a small program that runs in the board's memory
only, reads the flash and sends it over USB. It has no code that writes to the flash. It
is built with the firmware, see below.

To build both yourself you need Windows, Python and [arduino-cli](https://arduino.github.io/arduino-cli/) 1.6.0:

```
arduino-cli config init --additional-urls https://github.com/earlephilhower/arduino-pico/releases/download/global/package_rp2040_index.json
arduino-cli core update-index
arduino-cli core install rp2040:rp2040@6.4.0
arduino-cli lib install "U8g2@2.36.19" "Adafruit NeoPixel@1.15.6"
python firmware/build.py Pepinot.uf2
python firmware/backup_helper/build.py
```

TinyUSB comes with the core. Don't install the library *Adafruit TinyUSB*: it would be used instead. If arduino-cli has a
configuration already, use `arduino-cli config add board_manager.additional_urls` with that address for the first line.
With the same versions the result is exactly the published file (v0.8.0-alpha was made in a folder with a long path, which
changes the order of its parts: for that one add `--long-path`).

[PROTOCOL.md](PROTOCOL.md) describes the messages between the app and the keyboard.

## Run from source

With Python 3.12 or 3.13:

```powershell
py -3.13 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt -c constraints.txt
.\start.cmd
```

`constraints.txt` has the exact versions that Melopee is tested with. To test it, and to make the `.exe` and its `.zip`
(with Python 3.13.16 or newer):

```powershell
.venv\Scripts\python -m pip install -r requirements-dev.txt -c constraints.txt
.venv\Scripts\python -m pytest
.venv\Scripts\python tools\build_exe.py
```

The tests need no keyboard, no Spotify account and no network, and leave your settings alone.

## Licence and credits

[MIT](LICENSE), except for the [logos](THIRD_PARTY.md#not-under-the-mit-licence): all rights reserved. The idea, the keyboard and the first software are by [KnedlOF](https://github.com/KnedlOF); Melopee
and Pepinot are a new app and firmware that speak the same language. Other people's work in here is listed in
[THIRD_PARTY.md](THIRD_PARTY.md). Song names, covers and the Spotify logo belong to Spotify and its licensors. The
pictures on this page show made-up songs.
