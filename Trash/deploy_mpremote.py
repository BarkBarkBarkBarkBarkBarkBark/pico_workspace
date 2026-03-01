"""Deploy `pico/` folder to a MicroPython board using mpremote.

Usage:
  python tools/deploy_mpremote.py
  python tools/deploy_mpremote.py --port /dev/tty.usbmodemXXXX

Requires:
  pip install mpremote

Notes:
- This copies files from ./pico to the device filesystem root.
- It will create directories as needed.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
PICO_SRC = ROOT / "pico"


def run(cmd: list[str]) -> None:
    print("+", " ".join(cmd))
    subprocess.check_call(cmd)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", default=os.getenv("MPREMOTE_PORT"), help="Serial port")
    args = parser.parse_args()

    if not PICO_SRC.exists():
        print(f"Missing {PICO_SRC}", file=sys.stderr)
        return 2

    base = ["mpremote"]
    if args.port:
        base += ["connect", args.port]

    # Ensure dirs exist on device (mpremote fs mkdir is idempotent).
    run(base + ["fs", "mkdir", ":/app"])
    run(base + ["fs", "mkdir", ":/lib"])

    # Copy top-level entrypoints.
    run(base + ["fs", "cp", str(PICO_SRC / "main.py"), ":/main.py"])
    run(base + ["fs", "cp", str(PICO_SRC / "boot.py"), ":/boot.py"])

    # Copy app package.
    for path in sorted((PICO_SRC / "app").rglob("*.py")):
        rel = path.relative_to(PICO_SRC)
        run(base + ["fs", "cp", str(path), f":/{rel.as_posix()}"])

    # Copy any libs (optional).
    if (PICO_SRC / "lib").exists():
        for path in sorted((PICO_SRC / "lib").rglob("*.py")):
            rel = path.relative_to(PICO_SRC)
            run(base + ["fs", "cp", str(path), f":/{rel.as_posix()}"])

    print("Deploy complete.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
