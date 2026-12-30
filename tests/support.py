# SPDX-License-Identifier: GPL-3.0-or-later
"""Finds the package whatever it is called: the one folder in src/."""

import importlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(HERE), "src")
DATA = os.path.join(HERE, "data")
NAME = next(n for n in sorted(os.listdir(SRC))
            if os.path.isfile(os.path.join(SRC, n, "__init__.py")))
if SRC not in sys.path:
    sys.path.insert(0, SRC)


def module(path=""):
    """module("klipper.mesh") -> that part of the package."""
    return importlib.import_module(f"{NAME}.{path}" if path else NAME)
