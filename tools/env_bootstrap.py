"""Load f:\\CIDB\\.env into os.environ (python-dotenv)."""
from __future__ import annotations

import os
from pathlib import Path


def load_env() -> None:
    root = Path(__file__).resolve().parents[1]
    env_path = root / ".env"
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(env_path, override=False)

    # OpenAI client also reads OPENAI_API_KEY from the environment
    _ = os.environ.get("DATABASE_URL")
    _ = os.environ.get("OPENAI_API_KEY")
