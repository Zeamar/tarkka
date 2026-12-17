# SPDX-License-Identifier: GPL-3.0-or-later
"""The loudness of a media file's audio over time, for the waveform overview (ADR 0029).

:mod:`.levels` holds the measured levels, :mod:`.ffmpeg` measures them,
:mod:`.cache` keeps them between sessions and :mod:`.store` follows the
player and runs the measuring in a worker thread. :mod:`.scale` says how far
the waveform reaches for each level.
"""
