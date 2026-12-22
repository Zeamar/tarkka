# SPDX-License-Identifier: GPL-3.0-or-later
"""Word statistics of a track: counting, common words, word forms and the Words panel (ADR 0040)."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QSettings, Qt
from PySide6.QtTest import QTest

from tarkka.core.subtitles import words as words_module
from tarkka.core.subtitles.model import Cue, SubtitleTrack, TrackKind, TrackStatus
from tarkka.core.subtitles.store import SubtitleStore
from tarkka.core.subtitles.words import (
    STEM_LANGUAGES,
    STOP_LANGUAGES,
    Cancelled,
    WordCounter,
    WordEntry,
    WordForm,
    count_track,
    count_words,
    snowball_language,
    stop_words,
    word_entries,
    words,
)
from tarkka.features import builtin_features
from tarkka.features.api import FeatureSettings
from tarkka.features.transcript import TranscriptFeature
from tarkka.features.transcript import words as panel_module
from tarkka.features.transcript.feature import KEY_WATCH_ENABLED, KEY_WATCH_LIST
from tarkka.features.transcript.panel import TranscriptPanel
from tarkka.features.transcript.words import (
    COUNT_COLUMN,
    KEY_HIDDEN,
    WORD_COLUMN,
    WordsPanel,
    entry_tooltip,
)
from tarkka.ui.main_window import MainWindow
from tests.fakes import FakePlayer

FINNISH = [
    "Tietokone on hieno, ja se on uusi.",
    "Tietokoneella pelattiin, joo.",
    "Se oli tietokoneessa ja talossa.",
    "Commodore 64:llä ja C64:llä pelattiin.",
    "Hänen kätensä ja käsi.",
]
ENGLISH = [
    "The computer is on the table, and it is new.",
    "We played games on the computer, yeah.",
    "It was in the computers of the house.",
]


def make_track(
    key: str,
    lines: list[str],
    language: str = "fin",
    *,
    kind: TrackKind = TrackKind.EMBEDDED,
    activity: str = "",
) -> SubtitleTrack:
    cues = [Cue.from_markup(n * 5 + 1, n * 5 + 4, line) for n, line in enumerate(lines)]
    return SubtitleTrack(
        key=key,
        kind=kind,
        language=language,
        status=TrackStatus.READY,
        activity=activity,
        cues=cues,
    )


# -- words -----------------------------------------------------------------------


def test_words_are_runs_of_letters_and_digits() -> None:
    assert words("VIC-20 ja Amiga 500:lla, don\u2019t stop: C64:llä! x_y 12:30") == [
        "VIC-20", "ja", "Amiga", "500", "don\u2019t", "stop", "C64", "x", "y", "12", "30",
    ]  # fmt: skip
    # Decomposed letters are composed first, so "ä" stays inside its word.
    assert words("käsi") == ["käsi"]


def test_words_are_counted_case_folded_in_their_most_common_spelling() -> None:
    lines = ["Amiga amiga AMIGA Amiga", "a I Basic BASIC BASIC", "don\u2019t don't"]
    forms, total = count_words(lines)
    assert [(form.key, form.spelling, form.count) for form in forms] == [
        ("amiga", "Amiga", 4),
        ("basic", "BASIC", 3),
        ("don't", "don\u2019t", 2),  # apostrophes fold, the first spelling wins a tie
    ]
    assert total == 9  # one-letter words are left out


# -- languages and stop words ----------------------------------------------------


def test_every_stop_list_is_shipped_and_read() -> None:
    for language in STOP_LANGUAGES:
        stop = stop_words(language)
        assert len(stop) > 20, language
        assert not any("|" in word for word in stop), language
    finnish = stop_words("finnish")
    assert {"ja", "että", "minä", "niiden", "joo", "no", "okei"} <= finnish
    assert {"mä", "mulla", "tää", "oon"} <= finnish  # spoken forms of listed words
    assert "ihan" not in finnish and "tietokone" not in finnish
    assert "forms" not in stop_words("english")  # "| forms of BE" is a comment
    assert {"the", "don't", "yeah", "okay", "gonna"} <= stop_words("english")
    assert stop_words("estonian") == frozenset()  # a stemmer, but no list


def test_every_stemmed_language_has_a_stemmer() -> None:
    import snowballstemmer

    assert set(STEM_LANGUAGES.values()) <= set(snowballstemmer.algorithms())
    assert set(STOP_LANGUAGES) <= set(STEM_LANGUAGES.values())


def test_track_tags_name_snowball_languages(qapp) -> None:
    assert snowball_language("fin") == "finnish"
    assert snowball_language("fi") == "finnish"
    assert snowball_language("fi-FI") == "finnish"
    assert snowball_language("ger") == snowball_language("deu") == "german"
    assert snowball_language("nob") == snowball_language("nb") == "norwegian"
    assert snowball_language("pt_BR") == "portuguese"
    assert snowball_language("und") == snowball_language("") == ""
    assert snowball_language("jpn") == ""  # no stemmer


def test_an_untagged_track_takes_the_language_of_its_words() -> None:
    finnish = count_track(FINNISH, "", guess=True)
    assert (finnish.language, finnish.guessed) == ("finnish", True)
    english = count_track(ENGLISH, "", guess=True)
    assert (english.language, english.guessed) == ("english", True)
    unknown = count_track(["Zork grue xyzzy plugh"], "", guess=True)
    assert (unknown.language, unknown.guessed, unknown.stems) == ("", False, {})


def test_a_wrong_tag_gives_way_to_the_words() -> None:
    # Finnish lines tagged Dutch, as some files are.
    count = count_track(FINNISH, "dutch")
    assert (count.language, count.guessed) == ("finnish", True)
    tagged = count_track(FINNISH, "finnish")
    assert (tagged.language, tagged.guessed) == ("finnish", False)
    # Without a stop list the tag cannot be checked and is kept.
    assert count_track(FINNISH, "estonian").language == "estonian"


def test_counting_can_be_cancelled() -> None:
    with pytest.raises(Cancelled):
        count_track(FINNISH, "finnish", cancelled=lambda: True)


# -- the word list ---------------------------------------------------------------


def entries_of(count, **switches) -> list[tuple[str, int]]:
    return [(entry.spelling, entry.count) for entry in word_entries(count, **switches)]


def test_common_words_are_hidden_and_forms_grouped() -> None:
    count = count_track(FINNISH, "finnish")
    entries = word_entries(count)
    assert [(entry.spelling, entry.count) for entry in entries] == [
        ("Tietokone", 3),
        ("pelattiin", 2),
        ("64", 1),  # "64:llä" counts as "64"
        ("C64", 1),
        ("Commodore", 1),
        ("hieno", 1),
        ("käsi", 1),  # gradation: "käsi" and "kätensä" stay apart
        ("kätensä", 1),
        ("talossa", 1),
        ("uusi", 1),
    ]
    assert entries[0].keys == ("tietokone", "tietokoneella", "tietokoneessa")
    # Each form as a whole word: the hits are the lines counted.
    assert entries[0].query == '"Tietokone" | "Tietokoneella" | "tietokoneessa"'
    assert entries[0].watch_text == "Tietokone"  # finds the longer forms too
    single = next(entry for entry in entries if entry.spelling == "hieno")
    assert single.query == '"hieno"'  # a whole word: the hits are the lines counted
    assert single.watch_text == "hieno"
    # Not grouped, each form is a row of its own.
    assert ("Tietokoneella", 1) in entries_of(count, group=False)
    # Common words are listed, greyed, on request.
    shown = word_entries(count, show_common=True)
    assert [(entry.spelling, entry.common) for entry in shown[:3]] == [
        ("ja", True),
        ("Tietokone", False),
        ("on", True),
    ]
    assert not any(entry.common for entry in entries)


def test_entries_are_sorted_by_count_then_alphabetically() -> None:
    count = count_track(FINNISH, "finnish")
    counts = [(entry.count, entry.key) for entry in word_entries(count)]
    assert counts == sorted(counts, key=lambda item: (-item[0], item[1]))


def test_hidden_words_are_left_out_before_grouping() -> None:
    count = count_track(FINNISH, "finnish")
    hidden = {"tietokone"}
    entries = word_entries(count, hidden=hidden)
    group = next(entry for entry in entries if "tietokoneella" in entry.keys)
    assert group.keys == ("tietokoneella", "tietokoneessa") and group.count == 2
    shown = word_entries(count, hidden=hidden, show_common=True)
    full = next(entry for entry in shown if "tietokone" in entry.keys)
    assert not full.common  # only some of its forms are hidden
    assert "Hidden by you" not in entry_tooltip(full, hidden)
    alone = word_entries(count, group=False, hidden=hidden, show_common=True)
    hidden_entry = next(entry for entry in alone if entry.key == "tietokone")
    assert hidden_entry.common
    assert "Hidden by you" in entry_tooltip(hidden_entry, hidden)


def test_a_groups_tooltip_names_its_forms() -> None:
    entry = word_entries(count_track(FINNISH, "finnish"))[0]
    tip = entry_tooltip(entry)
    assert tip.splitlines()[:4] == [
        "3 forms:",
        "Tietokone (1)",
        "Tietokoneella (1)",
        "tietokoneessa (1)",
    ]
    assert tip.endswith("Click to search for all 3 forms")


def test_a_group_is_searched_and_watched_by_its_forms() -> None:
    # Snowball's Finnish stemmer gives all three the stem "an", which as a
    # substring would also find "ihan", "liian" and "varmaan".
    forms = (WordForm("anna", "Anna", 9), WordForm("annakaan", "annakaan", 2),
             WordForm("antako", "antako", 1))  # fmt: skip
    entry = WordEntry(forms, 12)
    assert entry.query == '"Anna" | "annakaan" | "antako"'
    assert entry.watch_text == "Anna | antako"  # "Anna" finds "annakaan"
    alone = WordEntry(forms[2:], 1)
    assert (alone.query, alone.watch_text) == ('"antako"', "antako")


# -- the worker ------------------------------------------------------------------


def test_the_counter_posts_only_the_latest_count(qtbot) -> None:
    counter = WordCounter()
    results = []
    counter.counted.connect(results.append)
    counter.count(FINNISH, "finnish")
    counter.count(ENGLISH, "english")
    assert counter.busy
    qtbot.waitUntil(lambda: not counter.busy)
    qtbot.wait(100)  # a superseded result, had it been posted, would arrive by now
    assert [count.language for count in results] == ["english"]

    counter.count(FINNISH, "finnish")
    counter.cancel()
    qtbot.wait(200)
    assert len(results) == 1 and not counter.busy


def test_the_counter_reports_a_failure(qtbot, monkeypatch) -> None:
    def broken(*_args, **_kwargs):
        raise ValueError("broken")

    monkeypatch.setattr(words_module, "count_track", broken)
    counter = WordCounter()
    with qtbot.waitSignal(counter.counted) as signal:
        counter.count(FINNISH, "finnish")
    assert signal.args == [None]


# -- the panel -------------------------------------------------------------------


@pytest.fixture
def player() -> FakePlayer:
    return FakePlayer()


@pytest.fixture
def store(player: FakePlayer, qapp) -> Iterator[SubtitleStore]:
    store = SubtitleStore(player, tools=None)
    yield store
    store.shutdown()


@pytest.fixture
def settings(tmp_path: Path) -> FeatureSettings:
    return FeatureSettings(QSettings(str(tmp_path / "s.ini"), QSettings.Format.IniFormat), "t")


@pytest.fixture
def make_panel(qtbot, player, store, settings):
    def make(*tracks: SubtitleTrack, show: bool = True) -> tuple[WordsPanel, TranscriptPanel]:
        player.finish_loading(Path("/videos/film.mkv"))
        for track in tracks:
            store.add_track(track)
        transcript = TranscriptPanel(player, store, settings)
        qtbot.addWidget(transcript)
        panel = WordsPanel(transcript, store, settings)
        qtbot.addWidget(panel)
        panel.resize(300, 500)
        if show:
            panel.show()
            qtbot.waitExposed(panel)
            qtbot.waitUntil(lambda: panel.count is not None)
        return panel, transcript

    return make


def listed(panel: WordsPanel) -> list[tuple[str, int]]:
    return [(entry.spelling, entry.count) for entry in panel.model.rows]


def test_the_panel_lists_the_words_of_the_transcripts_track(qtbot, make_panel) -> None:
    panel, transcript = make_panel(
        make_track("fi", FINNISH, "fin"), make_track("en", ENGLISH, "eng")
    )
    assert transcript.track is not None and transcript.track.key == "fi"
    assert listed(panel)[:2] == [("Tietokone", 3), ("pelattiin", 2)]
    assert panel._totals.text() == "24 words, 16 different, 10 listed · Finnish"

    transcript.select_track("en")
    qtbot.waitUntil(lambda: panel.count is not None and panel.count.language == "english")
    assert listed(panel)[:3] == [("computer", 3), ("games", 1), ("house", 1)]


def test_clicking_a_word_asks_for_a_search(qtbot, make_panel) -> None:
    panel, _transcript = make_panel(make_track("fi", FINNISH))
    view = panel._view
    asked: list[str] = []
    panel.search_requested.connect(asked.append)
    rect = view.visualRect(panel.model.index(0, WORD_COLUMN))
    QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())
    assert asked == ['"Tietokone" | "Tietokoneella" | "tietokoneessa"']


def test_the_headers_sort_by_count_or_alphabetically(qtbot, make_panel, settings) -> None:
    panel, _transcript = make_panel(make_track("fi", FINNISH))
    header = panel._view.header()

    def click(column: int) -> None:
        x = header.sectionViewportPosition(column) + header.sectionSize(column) // 2
        QTest.mouseClick(header.viewport(), Qt.MouseButton.LeftButton, pos=QPoint(x, 5))

    click(WORD_COLUMN)  # alphabetically, from A
    keys = [entry.key for entry in panel.model.rows]
    assert keys == sorted(keys) and keys[0] == "64"
    click(WORD_COLUMN)
    assert [entry.key for entry in panel.model.rows] == sorted(keys, reverse=True)
    click(COUNT_COLUMN)  # most common first
    assert listed(panel)[0] == ("Tietokone", 3)
    assert settings.value("words_sort_column") in (COUNT_COLUMN, str(COUNT_COLUMN))


def test_the_filter_narrows_the_list(qtbot, make_panel) -> None:
    panel, _transcript = make_panel(make_track("fi", FINNISH))
    panel.set_filter("koneella")  # a form of the group
    assert listed(panel) == [("Tietokone", 3)]
    assert panel._totals.text().endswith(", 1 listed · Finnish")
    panel.set_filter("")
    assert len(listed(panel)) == 10


def test_a_row_listed_for_another_form_names_that_form(qtbot, make_panel) -> None:
    panel, _transcript = make_panel(make_track("fi", FINNISH))

    def shown() -> list[str]:
        model = panel.model
        return [model.index(row, WORD_COLUMN).data() for row in range(model.rowCount())]

    panel.set_filter("KONEESSA")  # case folded, like the words
    assert shown() == ["Tietokone (tietokoneessa)"]
    panel.set_filter("kone")  # the word shown holds it: nothing to add
    assert shown() == ["Tietokone"]
    panel.set_filter("ssa")  # among several rows, only those listed for another form
    assert sorted(shown()) == ["Tietokone (tietokoneessa)", "talossa"]
    panel.set_filter("")
    assert "Tietokone" in shown()


def test_the_switches_group_forms_and_show_common_words(qtbot, make_panel, settings) -> None:
    panel, _transcript = make_panel(make_track("fi", FINNISH))
    panel.set_group_forms(False)
    assert ("Tietokoneella", 1) in listed(panel)
    assert settings.value("words_group") in (False, "false")
    panel.set_group_forms(True)
    panel.set_show_common(True)
    assert listed(panel)[0] == ("ja", 4)
    colour = panel.model.index(0, WORD_COLUMN).data(Qt.ItemDataRole.ForegroundRole)
    assert colour is not None  # greyed


def test_a_word_can_be_hidden_and_shown_again(qtbot, make_panel, settings) -> None:
    panel, _transcript = make_panel(make_track("fi", FINNISH))
    menu = panel.context_menu(panel.model.index(1, WORD_COLUMN))  # pelattiin
    texts = [action.text() for action in menu.actions()]
    assert texts[:3] == ['Search for "pelattiin"', "Add to watched words", "Hide this word"]
    group = panel.context_menu(panel.model.index(0, WORD_COLUMN))  # Tietokone, 3 forms
    assert group.actions()[0].text() == "Search for all 3 forms"
    menu.actions()[2].trigger()
    assert ("pelattiin", 2) not in listed(panel)
    assert settings.value(KEY_HIDDEN) == "pelattiin"

    panel.set_show_common(True)
    row = next(n for n, entry in enumerate(panel.model.rows) if entry.key == "pelattiin")
    menu = panel.context_menu(panel.model.index(row, WORD_COLUMN))
    again = next(action for action in menu.actions() if action.text() == "Show this word again")
    again.trigger()
    assert panel.hidden_words == frozenset() and settings.value(KEY_HIDDEN) == ""


def test_add_to_watched_words_asks_for_the_entry(qtbot, make_panel) -> None:
    panel, _transcript = make_panel(make_track("fi", FINNISH))
    wanted: list[str] = []
    panel.watch_requested.connect(wanted.append)
    for row in (0, 1):
        menu = panel.context_menu(panel.model.index(row, WORD_COLUMN))
        next(a for a in menu.actions() if a.text() == "Add to watched words").trigger()
    assert wanted == ["Tietokone", "pelattiin"]


def test_an_untagged_track_shows_the_guessed_language(qtbot, make_panel) -> None:
    panel, _transcript = make_panel(make_track("en", ENGLISH, ""))
    assert panel._totals.text().endswith("· English (guessed)")


def test_a_growing_track_is_counted_again_when_it_pauses(
    qtbot, make_panel, store, monkeypatch
) -> None:
    monkeypatch.setattr(panel_module, "GROWING_PAUSE_MS", 400)
    track = make_track(
        "speech", ENGLISH[:1], "en", kind=TrackKind.GENERATED, activity="Recognising"
    )
    panel, _transcript = make_panel(track)
    assert listed(panel)[0] == ("computer", 1)
    timer = panel._grow_timer

    track.add_cues([Cue.from_markup(30, 32, "Another computer")])
    store.track_changed("speech")
    assert panel.busy and timer.isActive()  # waits for the lines to pause
    qtbot.wait(150)
    track.progress = 0.5
    store.track_changed("speech")
    assert timer.remainingTime() < 300  # progress alone does not put the count off
    track.add_cues([Cue.from_markup(40, 42, "And a third computer")])
    store.track_changed("speech")
    assert timer.remainingTime() > 300  # new lines do
    assert listed(panel)[0] == ("computer", 1)
    qtbot.waitUntil(lambda: listed(panel)[0] == ("computer", 3))

    track.add_cues([Cue.from_markup(50, 52, "Computers, the end")])
    track.activity = ""
    store.track_changed("speech")  # finished: counted at once
    assert not timer.isActive()
    qtbot.waitUntil(lambda: listed(panel)[0] == ("computer", 4))


def test_the_panel_counts_only_while_it_is_seen(qtbot, make_panel, store) -> None:
    panel, _transcript = make_panel(make_track("fi", FINNISH), show=False)
    qtbot.wait(50)
    assert panel.count is None and not panel.busy
    panel.show()
    qtbot.waitUntil(lambda: panel.count is not None)
    panel.hide()
    store.add_track(make_track("fi", ENGLISH, "eng"))  # replaces the track
    qtbot.wait(50)
    assert panel.count is not None and panel.count.language == "finnish"
    panel.show()
    qtbot.waitUntil(lambda: panel.count is not None and panel.count.language == "english")


def test_the_panel_says_why_it_has_no_words(qtbot, make_panel, player, store) -> None:
    panel, _transcript = make_panel(make_track("fi", FINNISH))
    player.unload()
    qtbot.waitUntil(lambda: panel._pages.currentWidget() is panel._message)
    assert panel._message.text() == "No subtitles to count words in."
    assert panel.count is None and panel.model.rowCount() == 0

    player.finish_loading(Path("/videos/other.mkv"))
    image = SubtitleTrack(key="dvd", kind=TrackKind.EMBEDDED, status=TrackStatus.IMAGE)
    store.add_track(image)
    assert panel._message.text() == "This track has no text to count words in."

    player.finish_loading(Path("/videos/music.mkv"))
    store.add_track(make_track("sym", ["♪ ♪", "- I -"]))
    qtbot.waitUntil(lambda: panel.count is not None)
    assert panel._message.text() == "This track has no words to count."
    assert panel._pages.currentWidget() is panel._message and not panel._totals.isVisible()


# -- the window ------------------------------------------------------------------


@pytest.fixture
def window(qtbot, tmp_path: Path) -> Iterator[tuple[MainWindow, FakePlayer, QSettings]]:
    settings = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    settings.setValue(f"features/transcript/{KEY_WATCH_LIST}", "Amiga")
    player = FakePlayer()
    win = MainWindow(
        player,
        settings=settings,
        subtitles=SubtitleStore(player, tools=None),
        features=builtin_features(),
    )
    qtbot.addWidget(win)
    win.resize(1000, 700)
    win.show()
    qtbot.waitExposed(win)
    yield win, player, settings
    win.close()


def feature_of(win: MainWindow) -> TranscriptFeature:
    (feature,) = [f for f in win.features if isinstance(f, TranscriptFeature)]
    return feature


def message(win: MainWindow) -> str:
    label = win.video_area.message_label
    return label.text() if label.isVisible() else ""


def test_the_words_tab_counts_when_chosen_and_searches_in_the_transcript(qtbot, window) -> None:
    win, player, _settings = window
    feature = feature_of(win)
    words_panel, transcript = feature.words, feature.panel
    assert words_panel is not None and transcript is not None
    words_dock, transcript_dock = words_panel.parentWidget(), transcript.parentWidget()
    assert transcript_dock in win.tabifiedDockWidgets(words_dock)
    assert "Words panel" in [action.text() for action in win.menu("View").actions()]

    player.finish_loading(Path("/videos/film.mkv"))
    win.subtitles.add_track(make_track("fi", FINNISH))
    qtbot.wait(50)
    assert words_panel.count is None  # a tab behind the transcript: not counted

    words_dock.raise_()
    qtbot.waitUntil(lambda: words_panel.count is not None)
    words_panel.choose(0)
    assert transcript._search.text() == '"Tietokone" | "Tietokoneella" | "tietokoneessa"'
    assert [hit.cue_index for hit in transcript.hits] == [0, 1, 2]
    qtbot.waitUntil(lambda: not transcript.visibleRegion().isEmpty())
    assert words_panel.visibleRegion().isEmpty()  # behind the transcript again


def test_add_to_watched_words_extends_the_list(qtbot, window) -> None:
    win, _player, settings = window
    feature = feature_of(win)
    feature.watch_word("Tietokone")
    assert settings.value(f"features/transcript/{KEY_WATCH_LIST}") == "Amiga\nTietokone"
    assert message(win) == "Added Tietokone to the watched words"
    feature.watch_word("tietokone")
    assert message(win) == "Already watched: tietokone"
    assert settings.value(f"features/transcript/{KEY_WATCH_LIST}") == "Amiga\nTietokone"
    feature.watch_word("Anna | antako")
    feature.watch_word("antako|anna")  # the same alternatives
    assert message(win) == "Already watched: antako|anna"
    feature.set_watch_list("Amiga\nTietokone", True)

    feature.set_watch_list(feature.watch_list_text, False)
    feature.watch_word("C64")
    assert "Mark watched words" in message(win)
    assert settings.value(f"features/transcript/{KEY_WATCH_ENABLED}") in (False, "false")
