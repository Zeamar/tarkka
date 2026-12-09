# SPDX-License-Identifier: GPL-3.0-or-later
"""Speech recognition with FFmpeg's whisper filter (ADR 0034).

:mod:`.models` downloads and deletes the Whisper models, :mod:`.recognition`
runs FFmpeg on an audio stream and reads the recognised lines,
:mod:`.cache` keeps finished transcripts and :mod:`.languages` names the
languages Whisper knows.
"""
