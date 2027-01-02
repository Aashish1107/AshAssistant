"""Ash-Check: catch build and run errors, explain them, propose checked fixes, and review changed code.

C++ (GCC, CMake) is the first language pack. See ashcode/check/cli.py for the command line.
"""

from .analyze import analyze, detect, find_root
from .model import Diagnostic, Fix, Report, Suggestion

__all__ = ["analyze", "detect", "find_root", "Diagnostic", "Fix", "Report", "Suggestion"]
