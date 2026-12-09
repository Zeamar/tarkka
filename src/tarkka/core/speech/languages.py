# SPDX-License-Identifier: GPL-3.0-or-later
"""The languages Whisper recognises, and matching them to track language tags."""

from __future__ import annotations

from PySide6.QtCore import QLocale

#: Whisper's language codes and English names, in whisper.cpp's order (by
#: how much of each language the models were trained on).
WHISPER_LANGUAGES: dict[str, str] = {
    "en": "English", "zh": "Chinese", "de": "German", "es": "Spanish", "ru": "Russian",
    "ko": "Korean", "fr": "French", "ja": "Japanese", "pt": "Portuguese", "tr": "Turkish",
    "pl": "Polish", "ca": "Catalan", "nl": "Dutch", "ar": "Arabic", "sv": "Swedish",
    "it": "Italian", "id": "Indonesian", "hi": "Hindi", "fi": "Finnish", "vi": "Vietnamese",
    "he": "Hebrew", "uk": "Ukrainian", "el": "Greek", "ms": "Malay", "cs": "Czech",
    "ro": "Romanian", "da": "Danish", "hu": "Hungarian", "ta": "Tamil", "no": "Norwegian",
    "th": "Thai", "ur": "Urdu", "hr": "Croatian", "bg": "Bulgarian", "lt": "Lithuanian",
    "la": "Latin", "mi": "Maori", "ml": "Malayalam", "cy": "Welsh", "sk": "Slovak",
    "te": "Telugu", "fa": "Persian", "lv": "Latvian", "bn": "Bengali", "sr": "Serbian",
    "az": "Azerbaijani", "sl": "Slovenian", "kn": "Kannada", "et": "Estonian",
    "mk": "Macedonian", "br": "Breton", "eu": "Basque", "is": "Icelandic", "hy": "Armenian",
    "ne": "Nepali", "mn": "Mongolian", "bs": "Bosnian", "kk": "Kazakh", "sq": "Albanian",
    "sw": "Swahili", "gl": "Galician", "mr": "Marathi", "pa": "Punjabi", "si": "Sinhala",
    "km": "Khmer", "sn": "Shona", "yo": "Yoruba", "so": "Somali", "af": "Afrikaans",
    "oc": "Occitan", "ka": "Georgian", "be": "Belarusian", "tg": "Tajik", "sd": "Sindhi",
    "gu": "Gujarati", "am": "Amharic", "yi": "Yiddish", "lo": "Lao", "uz": "Uzbek",
    "fo": "Faroese", "ht": "Haitian Creole", "ps": "Pashto", "tk": "Turkmen",
    "nn": "Norwegian Nynorsk", "mt": "Maltese", "sa": "Sanskrit", "lb": "Luxembourgish",
    "my": "Burmese", "bo": "Tibetan", "tl": "Tagalog", "mg": "Malagasy", "as": "Assamese",
    "tt": "Tatar", "haw": "Hawaiian", "ln": "Lingala", "ha": "Hausa", "ba": "Bashkir",
    "jw": "Javanese", "su": "Sundanese", "yue": "Cantonese",
}  # fmt: skip

#: Tags whose ISO 639-1 code is not Whisper's code for the language.
_SPECIAL = {"jv": "jw", "jav": "jw", "nb": "no", "nob": "no", "nor": "no", "haw": "haw",
            "yue": "yue", "fil": "tl", "tgl": "tl"}  # fmt: skip


def whisper_language(tag: str) -> str:
    """Whisper's code for a track's language tag ("fin", "fi", "fi-FI"), or "".

    Tags are ISO 639-2 in most containers and ISO 639-1 or BCP 47 in some.
    "" for an empty, undetermined ("und") or unknown tag, or a language
    Whisper does not know.
    """
    tag = tag.strip().lower().replace("_", "-").split("-")[0]
    if not tag or tag in ("und", "mul", "zxx", "mis"):
        return ""
    if tag in _SPECIAL:
        return _SPECIAL[tag]
    if tag in WHISPER_LANGUAGES:
        return tag
    types = QLocale.LanguageCodeType.ISO639Part2 | QLocale.LanguageCodeType.ISO639Part3
    language = QLocale.codeToLanguage(tag, types)
    if language == QLocale.Language.AnyLanguage:
        return ""
    code = QLocale.languageToCode(language, QLocale.LanguageCodeType.ISO639Part1)
    code = _SPECIAL.get(code, code)
    return code if code in WHISPER_LANGUAGES else ""


def language_name(code: str) -> str:
    """The English name of a Whisper language code; the code itself if unknown."""
    return WHISPER_LANGUAGES.get(code, code)
