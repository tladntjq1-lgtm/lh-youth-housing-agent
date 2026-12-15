"""경로와 환경변수. 다른 모듈은 여기서만 경로를 읽는다."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

REPO_ROOT = Path(__file__).resolve().parents[2]
load_dotenv(REPO_ROOT / ".env")

MANUAL_DIR = REPO_ROOT / "data" / "manual"
VAR_DIR = Path(os.getenv("VAR_DIR", REPO_ROOT / "var"))
OUTBOX_DIR = Path(os.getenv("OUTBOX_DIR", VAR_DIR / "outbox"))
CHECKPOINT_DB = Path(os.getenv("CHECKPOINT_DB", VAR_DIR / "checkpoints.sqlite"))
FRONTEND_DIST = Path(os.getenv("FRONTEND_DIST", REPO_ROOT / "frontend" / "dist"))
