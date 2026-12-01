# `backend/jobhunt/adapters/__init__.py`

**Source:** [__init__.py](../../../../../backend/jobhunt/adapters/__init__.py)
**In one sentence:** Marks `adapters` as a Python package; it contains only a one-line docstring.

## What it does

The file exists so Python treats the folder as a package, which lets [registry.py](registry.md) list and import every module in it. Its docstring says there is one adapter per job platform and points to `base.JobAdapter` (the adapter contract, see [base.py](base.md)) and `registry.ADAPTERS` (the ordered list of adapters). It has no code.

## Where it fits

- [registry.py](registry.md) imports the package and uses its path to find adapter modules.
- See the [folder README](README.md) for an overview of all adapters.
