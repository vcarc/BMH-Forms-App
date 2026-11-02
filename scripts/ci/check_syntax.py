#!/usr/bin/env python3
"""Check that every Python source file in the repository parses.

Usage: check_syntax.py   run from the repository root
Parses every .py file under app, scripts and tests, and config.py. Prints nothing on success; a syntax error exits non-zero with
Python's own message.
"""
import ast
from pathlib import Path

DIRECTORIES = ('app', 'scripts', 'tests')
FILES = ('config.py',)


def check(root=Path('.')):
    """Parse every checked file under root; raises SyntaxError for the first file that does not parse."""
    paths = [path for directory in DIRECTORIES for path in (root / directory).rglob('*.py')]
    paths += [root / name for name in FILES]
    for path in paths:
        ast.parse(path.read_text(), filename=str(path.relative_to(root)))


if __name__ == '__main__':
    check()
