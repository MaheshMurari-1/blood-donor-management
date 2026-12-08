"""Convenience launcher script that works without installing the package."""

from __future__ import annotations

import sys
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from blood_donor_management.cli import main  # noqa: E402

if __name__ == "__main__":
    args = sys.argv[1:] or ["serve", "--seed"]
    sys.exit(main(args))
