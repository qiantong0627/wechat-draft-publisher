#!/usr/bin/env python3
"""Run the bundled WeChat draft CLI from an installed Codex plugin."""

from __future__ import annotations

import sys
from pathlib import Path


PLUGIN_ROOT = Path(__file__).resolve().parents[3]
SRC_DIR = PLUGIN_ROOT / "src"
if SRC_DIR.is_dir():
    sys.path.insert(0, str(SRC_DIR))

try:
    from wechat_draft_publisher.cli import main
except ModuleNotFoundError as exc:
    raise SystemExit(
        "Unable to load wechat-draft-publisher. "
        "Install the CLI with: python3 -m pip install ."
    ) from exc


if __name__ == "__main__":
    raise SystemExit(main())
