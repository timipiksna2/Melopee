# Changelog

The app is in **alpha**: features are still being added and settings may change between versions.
The keyboard firmware, Pepinot, has its own version (now v0.9.0-alpha). The app shows it in the bottom-right corner.

## 0.31.1-alpha — 2027-01-02

Mostly reliability. The keyboard also says more, and the window looks as before.

- **Bad connections:** a key press is no longer carried out twice when Spotify's answer gets lost, a press that waited
  longer than 5 seconds is dropped instead of hitting the next song, and the playback keys go to Windows sooner.
- **Fewer requests to Spotify:** while music plays, one every 5 to 20 seconds, also with the keyboard's original
  software (it was one per second), so Spotify's limits are reached less often.
- **Login:** logging out is final, also while the app is just renewing the login. A login that has expired (Spotify ends
  each one after six months) says so. What went wrong is told in words, and stays until something else is said.
- **Settings** survive a full disk, an unplugged PC and another program that has the file open. When they can't be saved,
  the window says so, and your choice still counts until you quit.
- **Every screen:** the window and its dialogs fit laptops at 150 % and more, small screens and several monitors, also
  after undocking. It never opens where there is no screen.
- **Without a mouse:** Tab, the arrow keys, space and Return work in the window and its dialogs, Page Up and Page
  Down in the Guide. Esc closes the dialog in front, not the Guide behind it.
- **Starting:** when Melopee is open for another user of the PC, or hangs, a second start says so instead of doing nothing.
- **App update:** there is a whole program in the folder at every moment, so turning off the PC does no harm. An update only
  ever deletes what an update made.
- **Keyboard software:** never writes to a board that may not be the keyboard. If the backup fails, the message says that
  nothing has changed and what to do.
- **Titles in Japanese, Arabic and other scripts** show on the keyboard at once instead of after about a second.
- The keyboard stays dark when Windows wakes up at night by itself, and gets the song again after it was plugged in.
- The audio graph and the Music lights listen to the right one of two equal monitors, and no longer stop after an error.
  The knob changes the volume of headphones within a second after plugging them in.
- Podcasts and your own files say *Songs only* when you press Like or Playlist.
- With the keyboard's original software, letting go of a key no longer counts as a second press.
- Logging out clears the song at once, also without a connection, and music paused just as the connection goes shows as paused.
- *Plain letters* leaves Cyrillic, Japanese and Korean titles as they are.
- **Shuffle and repeat:** when Spotify doesn't allow them for what is playing, the keyboard says so instead of
  *Spotify error*.
- **Knob:** it no longer feels stuck at 50 %. This needs Pepinot v0.9.0-alpha, which *Keyboard software* installs.
- **Updating:** the window no longer jumps while the percentage counts up.
- **Known problem:** some songs are on Spotify twice. If it plays another copy than the one you liked, the song shows as
  not liked, and the Like key is for that copy. Your own like stays.
- **Volume locked:** on a device that lets nobody else change its volume, the keyboard says so at once instead of
  showing its volume bar first.
- **Another device:** when the music moves to a TV, phone or speaker, the keyboard says which, because its keys and
  knob are for that one then. It also says when the music is back on this PC. A playlist that is gone or takes no songs is named, too.
- **No music on the TV by surprise:** when nothing is active, a key starts the music on this PC, another computer or a
  phone, never on a TV or speaker, and only here while Spotify is open here. What you choose in Spotify is controlled as
  before. After a network loss Pause works at once, and pressing it several times no longer cancels it out.
- With green lights: the Guide says what to do when they stay on after the PC was shut down.

## 0.31.0-alpha — 2026-12-28

- **Settings** have a place of their own, behind the gear above the tabs: keyboard version (RGB or green lights), knob
  calibration, keyboard software, start with Windows, animated tray icon and updates.
- The first start asks which keyboard you have, with RGB or with green lights.
- Melopee updates itself: *Update to v…* shows at the bottom right when there is a new version. One click downloads it,
  checks it, and starts the app again. If the files can't be replaced, the old version stays. It looks once a day
  (you can switch that off) or when you press *Look for updates*.
- Pressing Like twice to unlike works however fast you press, and at once. The second press counts for 0.6 seconds.
- The signs of the Multifunction and Playlist keys look like those on the keyboard.
- The pin at the top right keeps the window in front of all others.
- *Step by step* in the account card explains how to connect Spotify, with buttons that copy the texts for its form.
  Right-click > Paste works in the Client ID field.
- Says so when the keyboard's original driver (FlowPlaylist) is running as well: then every key is answered twice.
- Many small fixes: a dialog that ended up behind the window, lights that flared up when an effect ended, a knob value sent much later, playlists that didn't load
  after a lost connection, clearer messages when Spotify refuses the login.

## 0.30.0-alpha — 2026-12-28

- *Keyboard software*, above the tabs, updates the keyboard to Pepinot with one click, without a driver and
  as a rule without pressing anything on the board. It always saves what was on the keyboard first.
- That window looks on GitHub for a newer Pepinot, so the keyboard can be updated without a new Melopee. Every
  download is checked before the keyboard is touched. Offline it uses the Pepinot that comes with the app.
- Backups can be put back in the same window, and made at any time.
- Songs in Japanese, Korean, Chinese, Arabic, Greek and other scripts show on the keyboard instead of "????"
  (with Pepinot v0.8.0-alpha: *Keyboard software* installs it). The preview on the Display tab shows them too.
- Easier knob calibration: only fully down and fully up. The app works out the middle, shows what the knob
  reads there, and lets you move it. With the new Pepinot the knob also rests at 50 %, so it is easy to hit.
- The progress bar between the times keeps still: its ends no longer move with the width of the numbers (the
  screen of the keyboard needs the new Pepinot for it).
- Switching between the effects no longer hesitates.
- Pepinot's version is now written as the alpha it is: v7 was v0.7.0-alpha, the new one is v0.8.0-alpha.

## 0.29.0-alpha — 2026-12-28

- Works with the older keyboard that only has green lights: set *Key lights* on the Buttons tab to "Green only".
  Those lights are always on (the keyboard has a switch for them), so the Lights and Effects tabs go away. The
  screen's sleep, clock and night settings are then on the Display tab. Your colours are kept for "RGB".
- The Guide explains every step of making your own Spotify app and connecting it.

## 0.28.0-alpha — first public version

- Keys for Like, Previous, Play/Pause, Next, add to a playlist, and one you choose: play a playlist, shuffle
  or repeat. The knob sets Windows' or Spotify's volume.
- The keyboard's screen shows the song, the artist and where the song is, in five layouts.
- Lights: rainbow, one colour, a colour per key, fireplace, or moving with the music.
- Effects when a key is pressed and when music starts or pauses, with a preview.
- Resting and night hours: dimmer lights or a clock when nothing plays.
- Playback keys keep working through Windows when Spotify can't be reached.
