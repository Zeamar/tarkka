# SPDX-License-Identifier: GPL-3.0-or-later
"""Classification of files the user opens or drops onto the window."""

from __future__ import annotations

from pathlib import Path

#: Extensions of subtitle files that can be added to a playing video.
SUBTITLE_EXTENSIONS: frozenset[str] = frozenset(
    {".srt", ".ass", ".ssa", ".vtt", ".sub", ".sup", ".idx", ".smi", ".sami", ".ttml", ".lrc"}
)

#: Common video and audio extensions, used for the file dialog filter.
#: Anything that is not a subtitle file is still handed to the engine, which
#: knows far more formats than these lists.
VIDEO_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".mkv", ".mp4", ".m4v", ".webm", ".avi", ".mov", ".wmv", ".flv", ".mpg", ".mpeg",
        ".ts", ".m2ts", ".mts", ".vob", ".ogv", ".3gp", ".divx", ".asf", ".rm", ".rmvb",
    }
)  # fmt: skip
AUDIO_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".mp3", ".mp2", ".m4a", ".m4b", ".aac", ".flac", ".wav", ".ogg", ".oga", ".opus",
        ".wma", ".mka", ".ac3", ".eac3", ".dts", ".aif", ".aiff", ".ape", ".wv", ".amr",
    }
)  # fmt: skip


def is_subtitle_file(path: Path) -> bool:
    """True when the file looks like a subtitle file, judged by its extension."""
    return path.suffix.lower() in SUBTITLE_EXTENSIONS


def split_media_and_subtitles(paths: list[Path]) -> tuple[Path | None, list[Path]]:
    """Split dropped files into the media file to open and subtitle files to add.

    The first non-subtitle file is the media file; other non-subtitle files are
    ignored. Order of subtitle files is preserved.
    """
    media: Path | None = None
    subtitles: list[Path] = []
    for path in paths:
        if is_subtitle_file(path):
            subtitles.append(path)
        elif media is None:
            media = path
    return media, subtitles


def subtitle_dialog_filter() -> str:
    """Name filter string for a Qt file dialog that adds subtitle files."""
    subs = " ".join(f"*{ext}" for ext in sorted(SUBTITLE_EXTENSIONS))
    return f"Subtitle files ({subs});;All files (*)"


def file_dialog_filter() -> str:
    """Name filter string for a Qt file dialog; the first, media files, shows video and audio."""
    video = " ".join(f"*{ext}" for ext in sorted(VIDEO_EXTENSIONS))
    audio = " ".join(f"*{ext}" for ext in sorted(AUDIO_EXTENSIONS))
    subs = " ".join(f"*{ext}" for ext in sorted(SUBTITLE_EXTENSIONS))
    return (
        f"Media files ({video} {audio});;Video files ({video});;Audio files ({audio});;"
        f"Subtitle files ({subs});;All files (*)"
    )
