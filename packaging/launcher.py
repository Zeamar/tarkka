# SPDX-License-Identifier: GPL-3.0-or-later
"""Entry script of the release builds (PyInstaller needs a script, not a module)."""

from tarkka.app import main

raise SystemExit(main())
