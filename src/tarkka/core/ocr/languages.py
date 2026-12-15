# SPDX-License-Identifier: GPL-3.0-or-later
"""The languages Tarkka offers for text recognition, and matching them to track tags.

Tesseract names its models mostly by ISO 639-2/T codes (``deu``, ``fra``),
with a few of its own (``chi_sim``, ``srp_latn``, ``kmr``). Track language
tags are ISO 639-2 in most containers, often in the bibliographic form
(``ger``, ``fre``, ``dut``), and ISO 639-1 or BCP 47 in some (ADR 0038).
"""

from __future__ import annotations

#: The models offered (tessdata_fast's present-day languages) and their
#: English names. Historical languages and scripts, vertical writing, and
#: the orientation and equation models are left out.
LANGUAGES: dict[str, str] = {
    "afr": "Afrikaans", "amh": "Amharic", "ara": "Arabic", "asm": "Assamese",
    "aze": "Azerbaijani", "aze_cyrl": "Azerbaijani (Cyrillic)", "bel": "Belarusian",
    "ben": "Bengali", "bod": "Tibetan", "bos": "Bosnian", "bre": "Breton", "bul": "Bulgarian",
    "cat": "Catalan", "ceb": "Cebuano", "ces": "Czech", "chi_sim": "Chinese (Simplified)",
    "chi_tra": "Chinese (Traditional)", "chr": "Cherokee", "cos": "Corsican", "cym": "Welsh",
    "dan": "Danish", "deu": "German", "div": "Dhivehi", "dzo": "Dzongkha", "ell": "Greek",
    "eng": "English", "epo": "Esperanto", "est": "Estonian", "eus": "Basque",
    "fao": "Faroese", "fas": "Persian", "fil": "Filipino", "fin": "Finnish", "fra": "French",
    "fry": "Western Frisian", "gla": "Scottish Gaelic", "gle": "Irish", "glg": "Galician",
    "guj": "Gujarati", "hat": "Haitian Creole", "heb": "Hebrew", "hin": "Hindi",
    "hrv": "Croatian", "hun": "Hungarian", "hye": "Armenian", "iku": "Inuktitut",
    "ind": "Indonesian", "isl": "Icelandic", "ita": "Italian", "jav": "Javanese",
    "jpn": "Japanese", "kan": "Kannada", "kat": "Georgian", "kaz": "Kazakh", "khm": "Khmer",
    "kir": "Kyrgyz", "kmr": "Kurdish (Kurmanji)", "kor": "Korean", "lao": "Lao",
    "lav": "Latvian", "lit": "Lithuanian", "ltz": "Luxembourgish", "mal": "Malayalam",
    "mar": "Marathi", "mkd": "Macedonian", "mlt": "Maltese", "mon": "Mongolian",
    "mri": "Maori", "msa": "Malay", "mya": "Burmese", "nep": "Nepali", "nld": "Dutch",
    "nor": "Norwegian", "oci": "Occitan", "ori": "Odia", "pan": "Punjabi", "pol": "Polish",
    "por": "Portuguese", "pus": "Pashto", "que": "Quechua", "ron": "Romanian",
    "rus": "Russian", "sin": "Sinhala", "slk": "Slovak", "slv": "Slovenian", "snd": "Sindhi",
    "spa": "Spanish", "sqi": "Albanian", "srp": "Serbian (Cyrillic)",
    "srp_latn": "Serbian (Latin)", "sun": "Sundanese", "swa": "Swahili", "swe": "Swedish",
    "syr": "Syriac", "tam": "Tamil", "tat": "Tatar", "tel": "Telugu", "tgk": "Tajik",
    "tha": "Thai", "tir": "Tigrinya", "ton": "Tongan", "tur": "Turkish", "uig": "Uyghur",
    "ukr": "Ukrainian", "urd": "Urdu", "uzb": "Uzbek", "uzb_cyrl": "Uzbek (Cyrillic)",
    "vie": "Vietnamese", "yid": "Yiddish", "yor": "Yoruba",
}  # fmt: skip

#: Tags that are not the model's name: ISO 639-1 codes, ISO 639-2/B codes,
#: and codes for a language Tesseract has under another name.
_TAGS: dict[str, str] = {
    "af": "afr", "am": "amh", "ar": "ara", "as": "asm", "az": "aze", "be": "bel",
    "bn": "ben", "bo": "bod", "bs": "bos", "br": "bre", "bg": "bul", "ca": "cat",
    "cs": "ces", "zh": "chi_sim", "co": "cos", "cy": "cym", "da": "dan", "de": "deu",
    "dv": "div", "dz": "dzo", "el": "ell", "en": "eng", "eo": "epo", "et": "est",
    "eu": "eus", "fo": "fao", "fa": "fas", "fi": "fin", "fr": "fra", "fy": "fry",
    "gd": "gla", "ga": "gle", "gl": "glg", "gu": "guj", "ht": "hat", "he": "heb",
    "iw": "heb", "hi": "hin", "hr": "hrv", "hu": "hun", "hy": "hye", "iu": "iku",
    "id": "ind", "in": "ind", "is": "isl", "it": "ita", "jv": "jav", "ja": "jpn",
    "kn": "kan", "ka": "kat", "kk": "kaz", "km": "khm", "ky": "kir", "ku": "kmr",
    "ko": "kor", "lo": "lao", "lv": "lav", "lt": "lit", "lb": "ltz", "ml": "mal",
    "mr": "mar", "mk": "mkd", "mt": "mlt", "mn": "mon", "mi": "mri", "ms": "msa",
    "my": "mya", "ne": "nep", "nl": "nld", "no": "nor", "nb": "nor", "nn": "nor",
    "oc": "oci", "or": "ori", "pa": "pan", "pl": "pol", "pt": "por", "ps": "pus",
    "qu": "que", "ro": "ron", "mo": "ron", "ru": "rus", "si": "sin", "sk": "slk",
    "sl": "slv", "sd": "snd", "es": "spa", "sq": "sqi", "sr": "srp", "su": "sun",
    "sw": "swa", "sv": "swe", "ta": "tam", "tt": "tat", "te": "tel", "tg": "tgk",
    "th": "tha", "ti": "tir", "to": "ton", "tr": "tur", "ug": "uig", "uk": "ukr",
    "ur": "urd", "uz": "uzb", "vi": "vie", "yi": "yid", "ji": "yid", "yo": "yor",
    "tl": "fil",
    # ISO 639-2/B, and codes of the same language under another name
    "alb": "sqi", "arm": "hye", "baq": "eus", "bur": "mya", "chi": "chi_sim",
    "zho": "chi_sim", "cmn": "chi_sim", "yue": "chi_tra", "cze": "ces", "dut": "nld",
    "fre": "fra", "geo": "kat", "ger": "deu", "gre": "ell", "ice": "isl", "mac": "mkd",
    "mao": "mri", "may": "msa", "per": "fas", "rum": "ron", "mol": "ron", "slo": "slk",
    "tib": "bod", "wel": "cym", "scc": "srp", "scr": "hrv", "nob": "nor", "nno": "nor",
    "kur": "kmr", "tgl": "fil",
}  # fmt: skip

#: Script and region subtags that choose another model of the language.
_VARIANTS: dict[tuple[str, str], str] = {
    ("chi_sim", "hant"): "chi_tra", ("chi_sim", "tw"): "chi_tra",
    ("chi_sim", "hk"): "chi_tra", ("chi_sim", "mo"): "chi_tra",
    ("srp", "latn"): "srp_latn", ("aze", "cyrl"): "aze_cyrl", ("uzb", "cyrl"): "uzb_cyrl",
}  # fmt: skip


def model_language(tag: str) -> str:
    """The model for a track's language tag ("fin", "fi", "ger", "sr-Latn"), or "".

    "" for an empty, undetermined ("und") or unknown tag, or a language
    Tarkka offers no model for.
    """
    parts = tag.strip().lower().replace("_", "-").split("-")
    base = parts[0]
    if not base or base in ("und", "mul", "zxx", "mis"):
        return ""
    code = base if base in LANGUAGES else _TAGS.get(base, "")
    for subtag in parts[1:]:
        code = _VARIANTS.get((code, subtag), code)
    return code


def language_name(code: str) -> str:
    """The English name of a model's language; the code itself if unknown."""
    return LANGUAGES.get(code, code)
