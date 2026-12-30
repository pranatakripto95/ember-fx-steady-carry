"""make.fun sandbox entrypoint for Ember FX Steady Carry.

Offline and secret-free: copies the bind-by-receipt file PREDICTED.json
from beside this file (the grader mounts the repo at /bot) to
/output/PREDICTED.json, byte for byte, so two runs agree exactly.
The live trading bot is python/bot.py and never runs in the sandbox.
"""

import os
import shutil
import sys


def main() -> int:
    here = os.path.dirname(os.path.abspath(__file__))
    src = os.path.join(here, "PREDICTED.json")
    if not os.path.isfile(src):
        print(f"PREDICTED.json not found beside main.py ({src})", file=sys.stderr)
        return 1
    out_dir = "/output" if os.path.isdir("/output") else os.path.join(here, "output")
    os.makedirs(out_dir, exist_ok=True)
    dst = os.path.join(out_dir, "PREDICTED.json")
    # Copy raw bytes: no parsing, no re-serialising, identical every run.
    with open(src, "rb") as fsrc, open(dst, "wb") as fdst:
        shutil.copyfileobj(fsrc, fdst)
    print(f"copied {src} -> {dst} ({os.path.getsize(dst)} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
