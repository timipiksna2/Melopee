"""Make text displayable on the keyboard's small screen.

The display font (u8g2 helvB*_te) covers Latin-1 and Latin Extended-A, so č š ž ć đ work,
but it has no Cyrillic glyphs (missing glyphs are just skipped). Cyrillic is therefore
transliterated to Latin, Slovene/Serbian style (Ж → Ž, Ч → Č, Ш → Š).
"""

from __future__ import annotations

import unicodedata

_CYR = {
    "А": "A", "Б": "B", "В": "V", "Г": "G", "Ґ": "G", "Д": "D", "Ђ": "Đ", "Ѓ": "Ǵ", "Е": "E", "Ё": "Jo",
    "Є": "Je", "Ж": "Ž", "З": "Z", "Ѕ": "Dz", "И": "I", "І": "I", "Ї": "Ji", "Й": "J", "Ј": "J", "К": "K",
    "Ќ": "Ḱ", "Л": "L", "Љ": "Lj", "М": "M", "Н": "N", "Њ": "Nj", "О": "O", "П": "P", "Р": "R", "С": "S",
    "Т": "T", "Ћ": "Ć", "У": "U", "Ў": "U", "Ф": "F", "Х": "H", "Ц": "C", "Ч": "Č", "Џ": "Dž", "Ш": "Š",
    "Щ": "Šč", "Ъ": "", "Ы": "Y", "Ь": "", "Э": "E", "Ю": "Ju", "Я": "Ja",
}
CYRILLIC = {**_CYR, **{k.lower(): v.lower() for k, v in _CYR.items()}}
# Fix lowercase of letters whose Latin form has no simple .lower() problem but keep explicit ones:
CYRILLIC.update({"ѓ": "ǵ", "ќ": "ḱ"})
# Ǵ/Ḱ are outside Latin Extended-A; fall back to plain letters.
CYRILLIC.update({"Ѓ": "G", "ѓ": "g", "Ќ": "K", "ќ": "k"})

# Letters NFKD can't strip to ASCII.
_PLAIN = {"đ": "d", "Đ": "D", "ł": "l", "Ł": "L", "ø": "o", "Ø": "O", "ß": "ss", "æ": "ae", "Æ": "AE",
          "œ": "oe", "Œ": "OE", "þ": "th", "Þ": "Th", "ı": "i"}


# Typographic punctuation outside the font's range; very common in song titles.
_PUNCT = str.maketrans({"–": "-", "—": "-", "‐": "-", "‘": "'", "’": "'", "‚": ",", "“": '"', "”": '"',
                        "„": '"', "…": "...", "•": "·", " ": " ", "​": ""})


def strip_accents(text: str) -> str:
    text = "".join(_PLAIN.get(ch, ch) for ch in text)
    out = []
    for ch in unicodedata.normalize("NFC", text):
        parts = unicodedata.normalize("NFKD", ch)
        if parts[0].isascii():  # й, ガ and 한 are letters of their own, not и, カ and ㅎ with something added
            ch = "".join(p for p in parts if not unicodedata.combining(p))
        out.append(ch)
    return "".join(out)


def for_display(text: str, accents: str = "keep", cyrillic: str = "latin") -> str:
    """accents: 'keep' | 'plain'.  cyrillic: 'latin' | 'keep'."""
    text = text.translate(_PUNCT)
    if cyrillic == "latin":
        text = "".join(CYRILLIC.get(ch, ch) for ch in text)
    if accents == "plain":
        text = strip_accents(text)
    else:
        text = unicodedata.normalize("NFC", text)  # one code point per letter, as the font expects
    return text
