"""Environment smoke-check for the AGENT.md build flow."""

from __future__ import annotations

import os
import sys
from pathlib import Path


REQUIRED_LIBS = [
    "pandas",
    "numpy",
    "numba",
    "websockets",
    "dotenv",
    "redis",
    "asyncpg",
    "pytest",
    "loguru",
    "dataclasses_json",
]

OPTIONAL_LIBS = [
    "vectorbt",
]


def _check_libraries() -> bool:
    print("\n[Required Libraries]")
    ok = True
    for lib in REQUIRED_LIBS:
        try:
            mod = __import__(lib)
            version = getattr(mod, "__version__", "installed")
            print(f"  OK  {lib:<20} {version}")
        except Exception:
            print(f"  XX  {lib:<20} MISSING")
            ok = False
    return ok


def _check_optional_libraries() -> None:
    print("\n[Optional Libraries]")
    for lib in OPTIONAL_LIBS:
        try:
            mod = __import__(lib)
            version = getattr(mod, "__version__", "installed")
            print(f"  OK  {lib:<20} {version}")
        except Exception:
            print(f"  --  {lib:<20} not installed (optional)")


def _check_data_files() -> None:
    print("\n[Data Files]")
    data_root = Path(__file__).resolve().parent / "data"
    if not data_root.exists():
        print(f"  XX  data directory missing: {data_root}")
        return
    csv_files = sorted(data_root.rglob("*.csv"))
    if not csv_files:
        print(f"  XX  no CSV files found under: {data_root}")
        return
    for csv_file in csv_files:
        size_kb = csv_file.stat().st_size / 1024
        rel = csv_file.relative_to(data_root.parent)
        print(f"  OK  {str(rel):<45} {size_kb:8.1f} KB")


def _check_env_file() -> None:
    print("\n[.env File]")
    env_path = Path(__file__).resolve().parent / ".env"
    if env_path.exists():
        print("  OK  .env found")
    else:
        print("  XX  .env NOT found")


def main() -> int:
    print("=" * 55)
    print("  R75_BOT ENVIRONMENT CHECK")
    print("=" * 55)
    print("\n[Python]")
    print(f"  Executable : {sys.executable}")
    print(f"  Version    : {sys.version.split()[0]}")
    print(f"  Platform   : {sys.platform}")
    print("\n[Virtual Env]")
    venv = os.environ.get("VIRTUAL_ENV", "")
    print(f"  VIRTUAL_ENV: {venv if venv else 'NOT ACTIVE'}")
    if not venv:
        print("  WARNING: activate the project venv before running.")
    libs_ok = _check_libraries()
    _check_optional_libraries()
    _check_data_files()
    _check_env_file()
    print("\n" + "=" * 55)
    if libs_ok:
        print("  ALL CHECKS PASSED")
        print("=" * 55)
        return 0
    print("  ISSUES FOUND")
    print("=" * 55)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
