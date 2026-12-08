"""Verify installed executable and native module paths before lake execution."""

import importlib
import os
import sys
from pathlib import Path


def verify() -> None:
    prefix = Path(sys.prefix).resolve(strict=True)
    device = Path.home().stat().st_dev
    if sys.prefix == sys.base_prefix or prefix.stat().st_dev != device:
        raise ValueError("An internal virtual environment is required")
    required = [Path(sys.executable), Path(sys.base_prefix)]
    for module in ("_duckdb", "pyarrow.lib"):
        native = importlib.import_module(module).__file__
        if not native:
            raise ValueError("Native module has no verified origin")
        required.append(Path(native))
    for path in required:
        resolved = path.resolve(strict=True)
        if resolved.stat().st_dev != device:
            raise ValueError("Executable dependency is not on the internal SSD")
    if os.path.commonpath((prefix, Path(sys.executable))) != str(prefix):
        raise ValueError("Interpreter entry point is outside the environment")


if __name__ == "__main__":
    verify()
    print("Internal interpreter and DuckDB/PyArrow native imports verified.")
