# 0003. License GPL-3.0-or-later

- Status: accepted
- Date: 2026-11-28

## Context

Tarkka starts as a personal tool and may be published on GitHub as open
source. Commercial use is not a goal. The main dependencies are libmpv
(GPL-2.0-or-later in typical builds), FFmpeg (GPL in most Linux distribution
builds) and PySide6/Qt (LGPL-3.0).

## Decision

License Tarkka under **GPL-3.0-or-later**.

## Consequences

- Anyone may use, study, modify and share Tarkka; distributed modified versions
  must stay open under the same terms.
- Compatible with all current dependencies. A distributed binary that bundles
  libmpv would be GPL regardless, so a permissive license for our own code
  would bring little practical benefit.
- Every source file starts with `SPDX-License-Identifier: GPL-3.0-or-later`.
- New dependencies must have a GPL-3.0-compatible license; check before adding
  one.
- No copyrighted media in the repository. Test and sample media are generated
  with FFmpeg.
