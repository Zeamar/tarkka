# SPDX-License-Identifier: GPL-3.0-or-later
"""Load the scripts in packaging/, which is not a package, as modules for the tests."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from types import ModuleType

PACKAGING = Path(__file__).resolve().parent.parent / "packaging"


def load(name: str, module_name: str | None = None) -> ModuleType:
    """packaging/<name>.py as a module.

    The build scripts import packaging/fetch.py as ``fetch``, found next to
    them when they run; here it is loaded first under that name.
    """
    if name != "fetch" and "fetch" not in sys.modules:
        load("fetch")
    module_name = module_name or name
    spec = importlib.util.spec_from_file_location(module_name, PACKAGING / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = module  # for their dataclasses
    spec.loader.exec_module(module)
    return module
