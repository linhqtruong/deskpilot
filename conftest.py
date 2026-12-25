"""Pytest bootstrap for the repository root.

Its presence at the root makes pytest place the repository root on
``sys.path``, so the top-level ``evals`` package is importable from the
test suite. The ``deskpilot`` package itself resolves through the
editable install (with the ``pythonpath`` setting in ``pyproject.toml``
as a fallback).
"""
