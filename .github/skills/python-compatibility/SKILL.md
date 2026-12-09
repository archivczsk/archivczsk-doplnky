---
name: python-compatibility
description: Write or modify Python in this repository while maintaining compatibility with Python 2.7 and Python 3.8 or newer.
---

# Python compatibility for this repository

When creating or editing Python code in this repository, keep it compatible with **Python 2.7 and Python 3.8+**. This applies to syntax, standard-library APIs, dependencies, and runtime behavior.

## Compatibility requirements

- Write syntax accepted by Python 2.7. Do not use f-strings, function or variable annotations, `async`/`await`, `yield from`, keyword-only arguments, `nonlocal`, or exception chaining with `raise ... from`.
- Use only standard-library APIs available in Python 2.7 and Python 3.8. Account for renamed or moved modules and APIs, such as `urllib`, and avoid APIs introduced after Python 2.7.
- Preserve correct text and byte handling on both runtimes. Be deliberate about `str` versus `unicode`, encodings, and network or file data. Add a source encoding declaration when Python 2.7 files contain non-ASCII source text.
- Avoid Python-3-only conveniences such as zero-argument `super()`, `subprocess.run`, and `open(..., encoding=...)`. Use established project compatibility helpers where available; do not add a dependency just for compatibility without need.
- Keep changes consistent with nearby code and existing addon conventions.

## Validation

- Run relevant tests under Python 2.7 and Python 3.8+ when those interpreters are available.
- Do not treat successful Python 3 compilation or tests as proof of Python 2.7 compatibility. If a target interpreter is unavailable, state that validation limitation and check the changed syntax and APIs against the compatibility requirements above.
