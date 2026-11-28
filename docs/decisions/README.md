# Architecture decision records

Short records of significant decisions: what was decided, why, and what it
means. A decision is not edited afterwards; if it changes, a new record
supersedes the old one.

| No. | Decision | Status |
|-----|----------|--------|
| [0001](0001-libmpv-as-playback-engine.md) | libmpv as the playback engine | accepted |
| [0002](0002-python-and-pyside6.md) | Python and PySide6 (Qt 6) | accepted |
| [0003](0003-license-gpl-3.0-or-later.md) | License GPL-3.0-or-later | accepted |
| [0004](0004-mpv-render-api.md) | Draw video with the mpv render API | accepted |
| [0005](0005-software-decoding-by-default.md) | Software decoding by default | accepted |
| [0006](0006-qt-file-dialog.md) | Qt's own file dialog instead of the platform one | accepted |

Template for a new record:

```markdown
# NNNN. Title

- Status: proposed | accepted | superseded by NNNN
- Date: YYYY-MM-DD

## Context
## Decision
## Consequences
```
