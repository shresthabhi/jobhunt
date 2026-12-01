# `backend/jobhunt/__init__.py`

**Source:** [\_\_init\_\_.py](../../../../backend/jobhunt/__init__.py)
**In one sentence:** Marks `jobhunt` as a Python package; it contains only a one-line docstring.

## What it does

Python treats a folder as an importable package when it has an `__init__.py`. This file holds nothing but the docstring "jobhunt backend package." It runs no code, so importing `jobhunt` has no side effects.

## Where it fits

- Every module in [the package](README.md) is imported as `jobhunt.<module>` because of this file.
- Commands such as `python -m jobhunt.scrape` rely on it.
