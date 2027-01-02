# About

Melopee is an independent, open-source companion for a small desk keyboard and Spotify. It is not made,
sponsored or endorsed by Spotify. Song names, covers, playlists and the Spotify logo come from Spotify and
belong to Spotify and its licensors.

## Terms of use

- By connecting your Spotify account you accept these terms. If you don't, please don't connect it.
- Melopee is free and comes as it is, without any warranty. No warranty is made on behalf of Spotify either:
  all implied warranties about Spotify's platform, service and content are excluded, including
  merchantability, fitness for a purpose and non-infringement.
- You may change Melopee itself (MIT licence, which leaves out its logo), but not modify or make derivative works of Spotify's platform,
  service or content, nor decompile, reverse-engineer or disassemble them.
- The makers of Melopee alone are responsible for it. Spotify and other third parties are not liable for it.
- Spotify is a third-party beneficiary of these terms and may enforce them.
- You connect with your own Spotify developer app (its Client ID), so Spotify's Developer Terms apply to you too.
  Your developer app only works if you have Spotify Premium.

## Privacy

- Melopee has no server, no analytics, no advertising and no cookies. It talks to Spotify, only for
  what you see and do in it, and to GitHub for updates. Nothing is sent to its makers.
- About once a day, when you ask for it, and at a start while a new version is waiting, Melopee asks GitHub whether there
  is a newer Melopee. You can switch this off in the settings. It downloads and installs one only when you press Update.
- When you open the Keyboard software window, it asks GitHub for the newest firmware, and downloads it if you update.
- Each time it asks or downloads from GitHub, GitHub sees your IP address, as with any website, but nothing about you
  or your Spotify account.
- From your account it reads your name and picture, what is playing, whether a song is in your Liked Songs, and
  your playlists. It changes only what you ask for: playback, Liked Songs and the playlist you chose.
- On this PC, in %APPDATA%\Melopee, it keeps your settings (with your Client ID and the playlists you
  chose), the Spotify login, backups of the keyboard's software, and a log of connections, key presses and errors (an error
  can contain the ID of a song or playlist). Covers and song names are only held in
  memory. Anyone who can use your Windows account can read that folder.
- The audio graph and the Music lights listen to what your PC plays. That is measured live and never recorded.
- Log out deletes the login and the chosen playlists from this PC. You can also remove the app's access at
  spotify.com/account/apps.
- To remove everything: if you want the keyboard's original software back, restore it first (Keyboard software in the
  settings), because its backup is in the folder above. Then switch off Start with Windows, quit Melopee, and delete that
  folder and the one with the program.
- Questions: open an issue on the project's GitHub page.

## Credits

- The idea, the keyboard and the first software are by KnedlOF: FlowPlaylist and Spotify-keyboard-arduino
  (MIT licence). Melopee and Pepinot are a new app and firmware that speak the same language.
- Typeface: Lexend (SIL Open Font License).
- Made with Python, CustomTkinter, Pillow, Spotipy, pystray, pycaw, SoundCard, hidapi and NumPy. The licences
  are in the licenses folder of the download, and listed in THIRD_PARTY.md.
