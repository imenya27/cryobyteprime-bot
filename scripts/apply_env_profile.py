#!/usr/bin/env python3
from __future__ import annotations

import argparse
from collections import OrderedDict
from pathlib import Path
import re
import sys

KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def parse_profile(path: Path) -> "OrderedDict[str, str]":
    values: "OrderedDict[str, str]" = OrderedDict()
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in raw:
            raise ValueError(f"Invalid profile line (missing '='): {raw!r}")
        key, value = raw.split("=", 1)
        key = key.strip()
        if not KEY_RE.match(key):
            raise ValueError(f"Invalid profile key: {key!r}")
        values[key] = value.strip()
    return values


def apply_profile(env_text: str, profile: "OrderedDict[str, str]") -> tuple[str, list[str], list[str]]:
    lines = env_text.splitlines()
    touched: set[str] = set()
    updated: list[str] = []
    out: list[str] = []

    for raw in lines:
        stripped = raw.strip()
        if not stripped or stripped.startswith("#") or "=" not in raw:
            out.append(raw)
            continue

        key, _ = raw.split("=", 1)
        key = key.strip()
        if key in profile and KEY_RE.match(key):
            out.append(f"{key}={profile[key]}")
            touched.add(key)
            updated.append(key)
        else:
            out.append(raw)

    added: list[str] = []
    missing = [key for key in profile.keys() if key not in touched]
    if missing:
        if out and out[-1].strip():
            out.append("")
        out.append("# Added by scripts/apply_env_profile.py")
        for key in missing:
            out.append(f"{key}={profile[key]}")
            added.append(key)

    return ("\n".join(out) + "\n"), updated, added


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Apply an env profile file onto an existing .env without overwriting unrelated keys."
    )
    parser.add_argument(
        "--profile",
        required=True,
        help="Profile name in config/profiles (example: local_full, railway_slim)",
    )
    parser.add_argument(
        "--env-file",
        default=".env",
        help="Path to target env file (default: .env)",
    )
    parser.add_argument(
        "--profiles-dir",
        default="config/profiles",
        help="Directory containing profile env files (default: config/profiles)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview changes without writing the .env file",
    )
    args = parser.parse_args()

    env_path = Path(args.env_file)
    profile_path = Path(args.profiles_dir) / f"{args.profile}.env"

    if not profile_path.exists():
        print(f"[ERROR] Profile not found: {profile_path}", file=sys.stderr)
        return 1

    profile_values = parse_profile(profile_path)
    current_env = env_path.read_text(encoding="utf-8") if env_path.exists() else ""
    next_env, updated, added = apply_profile(current_env, profile_values)

    if args.dry_run:
        print(f"[DRY RUN] profile={args.profile} env={env_path}")
    else:
        env_path.write_text(next_env, encoding="utf-8")
        print(f"[OK] Applied profile={args.profile} to {env_path}")

    print(f"Updated keys ({len(updated)}): {', '.join(updated) if updated else '(none)'}")
    print(f"Added keys ({len(added)}): {', '.join(added) if added else '(none)'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
