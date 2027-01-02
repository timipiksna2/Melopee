"""Name, logo and accent colour of the public edition."""

NAME = "Melopee"                # must not contain "Spotify" ("for Spotify" in a description is fine)
FIRMWARE = "Pepinot"            # the keyboard's own software, also in its .ino
SLUG = "Melopee"                # settings folder, .exe, autostart entry
OLD_SLUG = ""                   # no earlier name to bring settings over from
ACCENT = "#EB7F38"              # marquee-orange (#E56A22), a little lighter: easier to look at under black text
ACCENT_HOVER = "#F39453"
ACCENT_DIM = "#87502C"          # outline of an open / active item
ACCENT_OFF = "#5A3018"          # label on a disabled accent button
WARN = "#F2C94C"                # yellow, so a warning doesn't look like the orange accent
PUBLIC = True                   # Spotify's logo by the song, terms and privacy notes, 4 px cover corners
