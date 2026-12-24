# src/engine/__main__.py
"""Command-line entry point for ``python -m src.engine``.

Finance-readable summary
------------------------
``python -m src.engine`` runs the model for one property and writes its workbook
and CSVs. This file exists so the package is runnable as a module; the CLI
itself lives in ``cli.py``.

Technical summary
-----------------
Re-exports ``main`` from ``cli`` and calls it under the module guard, so
``python -m src.engine`` behaves exactly as before the CLI was split out.
"""

from __future__ import annotations

from .cli import main

if __name__ == "__main__":
    main()