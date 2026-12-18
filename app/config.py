from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = BASE_DIR / "mentor.db"
SKILLS_DIR = BASE_DIR / "skills"
EXPORTS_DIR = BASE_DIR / "exports"
TIMEZONE = "Europe/Moscow"

BOT_TOKEN = os.getenv("BOT_TOKEN", "").strip()
PROXY_URL = os.getenv("PROXY_URL")
PROXYAPI_KEY = os.getenv("PROXYAPI_KEY", "").strip()
MODEL_NAME = os.getenv("MODEL_NAME", "gpt-4o").strip() or "gpt-4o"

_admin_raw = os.getenv("ADMIN_CHAT_ID", "0").strip()
try:
    ADMIN_CHAT_ID = int(_admin_raw)
except ValueError:
    ADMIN_CHAT_ID = 0

PROXYAPI_BASE_URL = "https://api.proxyapi.ru/openai/v1"
LLM_TIMEOUT = 45.0
LLM_MAX_RETRIES = 2
MAX_AGENT_ITERATIONS = 3
CHAT_HISTORY_LIMIT = 8
TELEGRAM_CHUNK_SIZE = 4000

SKILL_FILES = (
    "base_persona.md",
    "morning_plan.md",
    "evening_retro.md",
    "resume_review.md",
    "interview_prep.md",
    "networking.md",
)

FUNNEL_STAGES = (
    "Отклик",
    "Скрининг",
    "Техсекция",
    "Финал",
    "Оффер",
    "Отказ",
)

GAP_PRIORITIES = ("High", "Medium", "Low")


def require_runtime_config() -> None:
    missing = []
    if not BOT_TOKEN:
        missing.append("BOT_TOKEN")
    if not ADMIN_CHAT_ID:
        missing.append("ADMIN_CHAT_ID")
    if not PROXYAPI_KEY:
        missing.append("PROXYAPI_KEY")
    if missing:
        raise RuntimeError(
            "Не заданы обязательные переменные окружения: " + ", ".join(missing)
        )
