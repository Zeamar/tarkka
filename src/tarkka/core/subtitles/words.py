# SPDX-License-Identifier: GPL-3.0-or-later
"""Word statistics of a track: its words by count, common words hidden, forms grouped.

A word is a run of letters and digits, joined by an inner hyphen or
apostrophe ("VIC-20", "don't"). An ending written after a colon, as Finnish
writes the endings of abbreviations and numbers, counts with the word before
it: "C64:llä" counts as "C64". Words are counted case-folded, each shown in
its most common spelling, and words of one character are left out.

Common words are hidden with Snowball's stop word list for the track's
language (``tarkka/resources/stopwords``, BSD-3-Clause) and a few words of
speech that written lists lack. The language comes from the track's tag; an
untagged track takes the language whose list covers most of its words.
Snowball's stemmers (the ``snowballstemmer`` package, pure Python) group the
forms of a word that share a stem: "tietokone", "tietokoneen" and
"tietokoneessa" all give "tietokon" (ADR 0040).

:class:`WordCounter` counts and stems in a worker thread. The worker gets
plain strings and returns a :class:`WordCount` through a queued signal,
marked with a generation number so that the result of a superseded count is
dropped; no Qt object reaches it (ADR 0028).
"""

from __future__ import annotations

import contextlib
import logging
import os
import re
import threading
import unicodedata
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from functools import cache

from PySide6.QtCore import QLocale, QObject, Qt, Signal, Slot

from tarkka import resources

log = logging.getLogger(__name__)

#: Snowball's languages with a stop word list in ``resources/stopwords``.
STOP_LANGUAGES = (
    "danish", "dutch", "english", "finnish", "french", "german", "hungarian", "indonesian",
    "irish", "italian", "norwegian", "portuguese", "russian", "sesotho", "spanish", "swedish",
    "ukrainian",
)  # fmt: skip

#: Snowball's languages with a stemmer, by their ISO 639-1 codes.
STEM_LANGUAGES = {
    "ar": "arabic", "hy": "armenian", "eu": "basque", "ca": "catalan", "cs": "czech",
    "da": "danish", "nl": "dutch", "en": "english", "eo": "esperanto", "et": "estonian",
    "fi": "finnish", "fr": "french", "de": "german", "el": "greek", "hi": "hindi",
    "hu": "hungarian", "id": "indonesian", "ga": "irish", "it": "italian", "lt": "lithuanian",
    "ne": "nepali", "no": "norwegian", "nb": "norwegian", "nn": "norwegian", "fa": "persian",
    "pl": "polish", "pt": "portuguese", "ro": "romanian", "ru": "russian", "sr": "serbian",
    "st": "sesotho", "es": "spanish", "sv": "swedish", "ta": "tamil", "tr": "turkish",
    "uk": "ukrainian", "yi": "yiddish",
}  # fmt: skip
STEMMED_LANGUAGES = frozenset(STEM_LANGUAGES.values())

#: Words of speech that the written stop word lists lack, for transcripts:
#: fillers, and the spoken forms of words the lists have (Finnish "mä" for
#: "minä", "oon" for "olen"). Ordinary words stay listed, as in the lists.
SPOKEN_WORDS = {
    "finnish": (
        "joo", "no", "okei", "niinku", "öö", "hmm",
        "mä", "mun", "mua", "mulla", "mul", "multa", "mulle", "mussa", "musta", "muhun",
        "sä", "sun", "sua", "sulla", "sul", "sulta", "sulle", "sussa", "susta", "suhun",
        "tää", "tän", "toi", "ton", "tota", "tossa", "tosta", "tohon", "tolla", "tolta",
        "tolle", "nää", "noi",
        "oon", "oot", "ollaan", "ootte", "oo", "ollu", "mut",
    ),
    "english": ("yeah", "yep", "okay", "ok", "gonna", "wanna", "gotta", "um", "uh", "oh", "hmm"),
}  # fmt: skip

#: A language's stop words are at least this share of the words of a track in
#: that language. In the 35 tracks measured they were 22 to 59 % of the
#: words in the track's own language and at most 11 % in any other.
MIN_STOP_SHARE = 0.15
#: A tag is taken to be wrong when another language's stop words are at least
#: this many times as common in the track as the tagged language's. In the
#: two mis-tagged tracks measured they were over ten times as common.
WRONG_TAG_RATIO = 2.0
#: The stemmer checks whether its count was cancelled after this many forms.
STEM_BATCH = 500

#: A word, and an ending after a colon ("C64:llä") that is not counted.
_WORD = re.compile(r"([^\W_]+(?:[-\u2010\u2011'\u2019][^\W_]+)*)(?::[^\W\d_]+)?")
#: Apostrophes and hyphens that fold into the ASCII ones.
_FOLD = str.maketrans({"\u2019": "'", "\u2010": "-", "\u2011": "-"})
#: Language tags that name no language.
_NO_LANGUAGE = ("", "und", "mul", "zxx", "mis")


class Cancelled(Exception):
    """The count was superseded before it finished."""


@dataclass(frozen=True, slots=True)
class WordForm:
    """A word as written in the track, case folded, and how often it occurs."""

    #: The word case folded, apostrophes and hyphens made ASCII: what is counted.
    key: str
    #: The most common spelling in the track ("Amiga", "BASIC").
    spelling: str
    count: int


@dataclass(frozen=True, eq=False)
class WordCount:
    """The words of a track, from :func:`count_track`."""

    #: Every word form, most common first, then alphabetically.
    forms: tuple[WordForm, ...] = ()
    #: How many words the track has, one-character words left out.
    total: int = 0
    #: Snowball's name for the language used ("finnish"), "" when none.
    language: str = ""
    #: The language was guessed from the words: the track has no language tag.
    guessed: bool = False
    #: The stem of each form's key; empty when Snowball has no stemmer for the language.
    stems: Mapping[str, str] = field(default_factory=dict)

    @property
    def stemmed(self) -> bool:
        """Whether the forms can be grouped by stem."""
        return self.language in STEMMED_LANGUAGES


@dataclass(frozen=True, eq=False)
class WordEntry:
    """A row of the word list: a word, or with grouping the forms that share a stem."""

    #: The forms, most common first; one without grouping.
    forms: tuple[WordForm, ...]
    count: int
    #: Every form is a common word or hidden by the user.
    common: bool = False

    @property
    def spelling(self) -> str:
        """What the list shows: the most common form, in its most common spelling."""
        return self.forms[0].spelling

    @property
    def key(self) -> str:
        return self.forms[0].key

    @property
    def keys(self) -> tuple[str, ...]:
        return tuple(form.key for form in self.forms)

    @property
    def query(self) -> str:
        """What a click searches for.

        One form is searched as a whole word, in quotes, so that the hits are
        the lines counted. The forms of a group are searched by the longest
        beginning they share, which the substring search finds in each.
        """
        if len(self.forms) == 1:
            return f'"{self.spelling}"'
        stem = self.shared_beginning
        return stem if stem else f'"{self.spelling}"'

    @property
    def watch_text(self) -> str:
        """The entry for the watch list: the word or the group's shared beginning.

        Without quotes, so that other inflected forms are found in other files.
        """
        if len(self.forms) == 1:
            return self.spelling
        return self.shared_beginning or self.spelling

    @property
    def shared_beginning(self) -> str:
        """The longest beginning all forms share (two characters at least), or ""."""
        prefix = os.path.commonprefix(list(self.keys))  # noqa: RUF071 - characters, not paths
        if len(prefix) < 2:
            return ""
        spelling = self.spelling
        folded = spelling.casefold().translate(_FOLD)
        if len(folded) == len(spelling) and folded.startswith(prefix):
            return spelling[: len(prefix)]  # in the shown spelling, "Amiga" rather than "amiga"
        return prefix


# -- counting ----------------------------------------------------------------------


def fold(word: str) -> str:
    """What a word is counted as: case folded, apostrophes and hyphens made ASCII."""
    return word.casefold().translate(_FOLD)


def words(text: str) -> list[str]:
    """The words of a text as written, colon endings left out."""
    return [match.group(1) for match in _WORD.finditer(unicodedata.normalize("NFC", text))]


def count_words(lines: Iterable[str]) -> tuple[list[WordForm], int]:
    """The word forms of the lines, most common first, and the number of words."""
    spellings: Counter[str] = Counter()
    for line in lines:
        spellings.update(words(line))
    counts: Counter[str] = Counter()
    best: dict[str, tuple[int, str]] = {}  # key → (count, spelling) of its most common spelling
    for spelling, count in spellings.items():  # in order of first appearance
        key = fold(spelling)
        if len(key) < 2:
            continue
        counts[key] += count
        if key not in best or count > best[key][0]:
            best[key] = (count, spelling)
    forms = [WordForm(key, best[key][1], count) for key, count in counts.items()]
    forms.sort(key=lambda form: (-form.count, form.key))
    return forms, sum(counts.values())


# -- languages ---------------------------------------------------------------------


def snowball_language(tag: str) -> str:
    """Snowball's name for a track's language tag ("fin", "fi", "fi-FI"), or "".

    Tags are ISO 639-2 in most containers and ISO 639-1 or BCP 47 in some.
    "" for a tag that names no language or one Snowball does not know.
    """
    code = tag.strip().lower().replace("_", "-").split("-")[0]
    if code in _NO_LANGUAGE:
        return ""
    if len(code) == 3:
        types = QLocale.LanguageCodeType.ISO639Part2 | QLocale.LanguageCodeType.ISO639Part3
        language = QLocale.codeToLanguage(code, types)
        if language == QLocale.Language.AnyLanguage:
            return ""
        code = QLocale.languageToCode(language, QLocale.LanguageCodeType.ISO639Part1)
    return STEM_LANGUAGES.get(code, "")


def needs_guess(tag: str) -> bool:
    """Whether a track's language must be guessed from its words: it has no tag."""
    return tag.strip().lower() in _NO_LANGUAGE


@cache
def stop_words(language: str) -> frozenset[str]:
    """The common words of a language: Snowball's stop words and words of speech.

    Empty for a language without a list. In the list's files a vertical bar
    starts a comment; a line can hold several words.
    """
    if language not in STOP_LANGUAGES:
        return frozenset()
    path = resources.path("stopwords") / f"{language}.txt"
    found: set[str] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        found.update(fold(word) for word in line.split("|", 1)[0].split())
    found.update(SPOKEN_WORDS.get(language, ()))
    return frozenset(found)


def stop_share(forms: Sequence[WordForm], language: str) -> float:
    """The share of the words that are stop words of the language."""
    total = sum(form.count for form in forms)
    stop = stop_words(language)
    return sum(form.count for form in forms if form.key in stop) / total if total else 0.0


def guess_language(forms: Sequence[WordForm]) -> str:
    """The language whose stop words make up most of the words, if enough of them; or ""."""
    counts = {form.key: form.count for form in forms}
    total = sum(counts.values())
    if not total:
        return ""
    best, best_share = "", 0.0
    for language in STOP_LANGUAGES:
        share = sum(counts.get(word, 0) for word in stop_words(language)) / total
        if share > best_share:
            best, best_share = language, share
    return best if best_share >= MIN_STOP_SHARE else ""


def stem_forms(
    language: str, keys: Iterable[str], cancelled: Callable[[], bool] = lambda: False
) -> dict[str, str]:
    """The stem of each key, from Snowball's stemmer for the language; {} without one.

    Raises :class:`Cancelled` when ``cancelled`` says so, checked every
    :data:`STEM_BATCH` forms.
    """
    if language not in STEMMED_LANGUAGES:
        return {}
    import snowballstemmer  # loaded on first use: its 38 stemmers take 0.1 s to import

    stemmer = snowballstemmer.stemmer(language)
    stems: dict[str, str] = {}
    for number, key in enumerate(keys):
        if number % STEM_BATCH == 0 and cancelled():
            raise Cancelled
        stems[key] = stemmer.stemWord(key)
    return stems


def count_track(
    lines: Sequence[str],
    language: str,
    *,
    guess: bool = False,
    cancelled: Callable[[], bool] = lambda: False,
) -> WordCount:
    """Count the words of a track's lines and stem them. Runs in a worker.

    ``language`` is Snowball's name for the track's language tag (see
    :func:`snowball_language`). With ``guess`` (the track has no tag) the
    language is guessed from the words. A tagged language with a stop word
    list is checked too: if another language's stop words are far more
    common in the track (:data:`WRONG_TAG_RATIO`), the tag is wrong and that
    language is used.
    """
    forms, total = count_words(lines)
    if cancelled():
        raise Cancelled
    guessed = False
    if (guess and not language) or language in STOP_LANGUAGES:
        likely = guess_language(forms)
        if likely and likely != language:
            tagged = stop_share(forms, language) if language else 0.0
            if stop_share(forms, likely) >= WRONG_TAG_RATIO * tagged:
                language, guessed = likely, True
    stems = stem_forms(language, (form.key for form in forms), cancelled)
    return WordCount(tuple(forms), total, language, guessed, stems)


def word_entries(
    count: WordCount,
    *,
    group: bool = True,
    hidden: Collection[str] = frozenset(),
    show_common: bool = False,
) -> list[WordEntry]:
    """The rows of the word list, most common first.

    Common words (the language's stop words and the ``hidden`` keys) are left
    out unless ``show_common``; they are left out before grouping, so a group
    counts only the forms that are listed. With ``group`` and a stemmer, the
    forms with the same stem make one entry.
    """
    stop = stop_words(count.language)

    def common(form: WordForm) -> bool:
        return form.key in stop or form.key in hidden

    forms = [form for form in count.forms if show_common or not common(form)]
    if group and count.stems:
        groups: dict[str, list[WordForm]] = {}
        for form in forms:  # most common first, so each group starts with its most common form
            groups.setdefault(count.stems.get(form.key, form.key), []).append(form)
        bundles: Iterable[list[WordForm]] = groups.values()
    else:
        bundles = ([form] for form in forms)
    entries = [
        WordEntry(
            tuple(bundle),
            sum(form.count for form in bundle),
            all(common(form) for form in bundle),
        )
        for bundle in bundles
    ]
    entries.sort(key=lambda entry: (-entry.count, entry.key))
    return entries


# -- the worker --------------------------------------------------------------------


class WordCounter(QObject):
    """Counts the words of a track in a worker thread.

    Each :meth:`count` supersedes the one before: that one is cancelled, and
    a result still on its way is recognised by its generation number and
    dropped. :attr:`counted` carries the :class:`WordCount`, or None when
    counting failed.
    """

    counted = Signal(object)

    #: Internal: (generation, result) posted by the worker.
    _finished = Signal(int, object)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._generation = 0
        self._cancel: threading.Event | None = None
        self._finished.connect(self._on_finished, Qt.ConnectionType.QueuedConnection)

    @property
    def busy(self) -> bool:
        return self._cancel is not None

    def count(self, lines: Sequence[str], language: str, *, guess: bool = False) -> None:
        """Count these lines (plain strings) in a worker; see :func:`count_track`."""
        self.cancel()
        cancel = self._cancel = threading.Event()
        thread = threading.Thread(
            target=self._run,
            args=(self._generation, cancel, list(lines), language, guess),
            daemon=True,
            name="tarkka-words",
        )
        thread.start()

    def cancel(self) -> None:
        """Forget the count in progress, if any."""
        if self._cancel is not None:
            self._cancel.set()
            self._cancel = None
        self._generation += 1

    def _run(
        self,
        generation: int,
        cancel: threading.Event,
        lines: list[str],
        language: str,
        guess: bool,
    ) -> None:
        """Runs in the worker thread."""
        try:
            result: WordCount | None = count_track(
                lines, language, guess=guess, cancelled=cancel.is_set
            )
        except Cancelled:
            return
        except Exception:
            log.exception("Counting the words of a track failed")
            result = None
        if cancel.is_set():
            return
        with contextlib.suppress(RuntimeError):  # the counter is being destroyed
            self._finished.emit(generation, result)

    @Slot(int, object)
    def _on_finished(self, generation: int, result: WordCount | None) -> None:
        if generation != self._generation:
            return
        self._cancel = None
        self.counted.emit(result)
