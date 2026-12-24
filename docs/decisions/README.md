# Architecture decision records

Short records of significant decisions: what was decided, why, and what it
means. A decision is not edited afterwards; if it changes, a new record
supersedes the old one. Later findings that leave the decision unchanged may
be appended as a dated follow-up section.

| No. | Decision | Status |
|-----|----------|--------|
| [0001](0001-libmpv-as-playback-engine.md) | libmpv as the playback engine | accepted |
| [0002](0002-python-and-pyside6.md) | Python and PySide6 (Qt 6) | accepted |
| [0003](0003-license-gpl-3.0-or-later.md) | License GPL-3.0-or-later | accepted |
| [0004](0004-mpv-render-api.md) | Draw video with the mpv render API | accepted |
| [0005](0005-software-decoding-by-default.md) | Software decoding by default | accepted |
| [0006](0006-qt-file-dialog.md) | Qt's own file dialog instead of the platform one | accepted |
| [0007](0007-feature-module-interface.md) | Feature modules on a plugin-ready interface | accepted |
| [0008](0008-subtitle-text-with-ffmpeg.md) | Subtitle text with FFmpeg, aligned to the engine's timeline, cached | accepted |
| [0009](0009-transcript-panel-defaults.md) | Transcript panel layout, jump pre-roll and search results | accepted |
| [0010](0010-bilinear-chroma-with-hardware-decoding.md) | Bilinear chroma scaling with hardware decoding | accepted |
| [0011](0011-zoom-and-pan-through-the-player.md) | Zoom and pan through the Player interface | accepted |
| [0012](0012-video-surface-for-features.md) | Video surface in the feature context | accepted |
| [0013](0013-picture-feature-defaults.md) | Picture feature: controls and defaults | accepted |
| [0014](0014-screenshots-through-the-render-api.md) | Screenshots drawn through the render API | accepted |
| [0015](0015-inspection-tool-defaults.md) | Inspection tools: controls and defaults | accepted |
| [0016](0016-bookmarks-next-to-the-video.md) | Bookmarks stored next to the video | accepted |
| [0017](0017-media-information-and-audio-meter.md) | Media information and the audio level meter | accepted |
| [0018](0018-release-builds.md) | Release builds: PyInstaller, a Windows zip and a Linux AppImage | accepted |
| [0019](0019-bilinear-scaling-with-software-opengl.md) | Bilinear scaling with software OpenGL and libmpv before 0.42 | accepted |
| [0020](0020-exact-zoom-with-an-aligned-render-target.md) | Exact zoom with a render target aligned to video pixels | accepted |
| [0021](0021-renderer-options-without-waiting.md) | Renderer options are changed without waiting for mpv | accepted |
| [0022](0022-closing-the-media.md) | Closing the media without quitting | accepted |
| [0023](0023-bookmark-file-compatibility.md) | Bookmark files: additive fields keep version 1 and survive rewrites | accepted |
| [0024](0024-source-code-of-bundled-binaries.md) | Source code of the bundled binaries: build the Windows media libraries ourselves | accepted |
| [0025](0025-audio-equalizer.md) | One audio equalizer, with bass and treble as its outer bands | accepted |
| [0026](0026-a-b-loop-audio-gap.md) | A shorter audio dropout where the A–B loop jumps back | accepted |
| [0027](0027-audio-clean-up-and-equalizer-presets.md) | Audio clean-up filters and equalizer presets for listening | accepted |
| [0028](0028-garbage-collection-on-the-gui-thread.md) | Cyclic garbage is collected on the GUI thread only | accepted |
| [0029](0029-waveform-overview-on-a-timeline-strip.md) | A waveform overview on a timeline strip | accepted |
| [0030](0030-notice-of-upstream-updates.md) | Notice of upstream updates to the bundled components | accepted |
| [0031](0031-linux-media-libraries-from-source.md) | Linux media libraries built from pinned sources | accepted |
| [0032](0032-stripped-libraries-in-the-appimage.md) | Stripped libraries in the AppImage | accepted |
| [0033](0033-media-inside-archives.md) | Media inside archives | accepted |
| [0034](0034-speech-recognition.md) | Speech recognition with whisper.cpp through FFmpeg | accepted |
| [0035](0035-generated-subtitles-on-screen.md) | Generated subtitles on screen as mpv memory subtitles | accepted |
| [0036](0036-thorough-speech-model.md) | A Thorough speech model: large-v3 with beam search | accepted |
| [0037](0037-speech-recognition-on-the-graphics-card.md) | Speech recognition on the graphics card with Vulkan | accepted |
| [0038](0038-text-recognition-of-image-subtitles.md) | Text recognition of image subtitles with Tesseract in FFmpeg | accepted |
| [0039](0039-translating-speech-into-english.md) | Translating speech into English with Whisper | accepted |
| [0040](0040-watched-words-and-word-statistics.md) | Watched words and word statistics of a track | accepted |
| [0041](0041-editing-recognised-text.md) | Editing recognised text | accepted |

Template for a new record:

```markdown
# NNNN. Title

- Status: proposed | accepted | superseded by NNNN
- Date: YYYY-MM-DD

## Context
## Decision
## Consequences
```
