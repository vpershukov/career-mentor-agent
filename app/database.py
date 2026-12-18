from __future__ import annotations

import csv
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import aiosqlite

from app.config import (
    BASE_DIR,
    DB_PATH,
    EXPORTS_DIR,
    SKILL_FILES,
    SKILLS_DIR,
    TIMEZONE,
)

TODO_STUB_PREFIX = "# TODO: Наполнить навык"

SKILL_STUBS: dict[str, str] = {
    "base_persona.md": (
        f"{TODO_STUB_PREFIX} «Базовая персона».\n\n"
        "Роль: персональный AI-ментор кандидата на QA Lead / Head of QA.\n"
        "Стиль: прямой, структурный, без воды. Отвечай на русском."
    ),
    "morning_plan.md": (
        f"{TODO_STUB_PREFIX} «Утренний план».\n\n"
        "Собери план дня: воронка, пробелы, подготовка к интервью, нетворкинг."
    ),
    "evening_retro.md": (
        f"{TODO_STUB_PREFIX} «Вечерняя ретроспектива».\n\n"
        "Помоги подвести итоги дня, выделить wins/блокеры и сохранить выжимку."
    ),
    "resume_review.md": (
        f"{TODO_STUB_PREFIX} «Разбор резюме».\n\n"
        "Разбирай резюме и отклики под роли QA Lead / Head of QA."
    ),
    "interview_prep.md": (
        f"{TODO_STUB_PREFIX} «Подготовка к интервью».\n\n"
        "Готовь к скринингу, техсекции и финалу: STAR, метрики, лидерство."
    ),
    "networking.md": (
        f"{TODO_STUB_PREFIX} «Нетворкинг».\n\n"
        "Пиши короткие сообщения для LinkedIn/Telegram и follow-up."
    ),
}


def _now() -> datetime:
    return datetime.now(ZoneInfo(TIMEZONE))


def _now_iso() -> str:
    return _now().isoformat(timespec="seconds")


def _today() -> str:
    return _now().date().isoformat()


async def _connect() -> aiosqlite.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = await aiosqlite.connect(DB_PATH)
    conn.row_factory = aiosqlite.Row
    await conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _ensure_skill_stubs() -> None:
    SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    for name in SKILL_FILES:
        path = SKILLS_DIR / name
        if path.exists():
            continue
        path.write_text(SKILL_STUBS[name] + "\n", encoding="utf-8")


async def init_storage() -> None:
    _ensure_skill_stubs()
    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    conn = await _connect()
    try:
        await conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS profile (
                key TEXT PRIMARY KEY,
                value TEXT,
                updated_at TEXT
            );

            CREATE TABLE IF NOT EXISTS funnel (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company TEXT,
                role TEXT,
                stage TEXT,
                last_contact TEXT,
                notes TEXT
            );

            CREATE TABLE IF NOT EXISTS gaps (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                topic TEXT,
                priority TEXT,
                status TEXT DEFAULT 'В работе',
                notes TEXT
            );

            CREATE TABLE IF NOT EXISTS daily_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                date TEXT,
                report TEXT,
                summary TEXT
            );

            CREATE TABLE IF NOT EXISTS chat_history (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                role TEXT,
                content TEXT,
                created_at TEXT
            );
            """
        )
        await conn.commit()
    finally:
        await conn.close()


async def get_profile(key: str) -> str | None:
    conn = await _connect()
    try:
        cur = await conn.execute("SELECT value FROM profile WHERE key = ?", (key,))
        row = await cur.fetchone()
        return None if row is None else row["value"]
    finally:
        await conn.close()


async def set_profile(key: str, value: str) -> None:
    conn = await _connect()
    try:
        await conn.execute(
            """
            INSERT INTO profile (key, value, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value = excluded.value,
                updated_at = excluded.updated_at
            """,
            (key, value, _now_iso()),
        )
        await conn.commit()
    finally:
        await conn.close()


async def save_resume(text: str) -> None:
    await set_profile("resume", text)


async def get_resume() -> str | None:
    return await get_profile("resume")


async def list_funnel() -> list[dict[str, Any]]:
    conn = await _connect()
    try:
        cur = await conn.execute(
            """
            SELECT id, company, role, stage, last_contact, notes
            FROM funnel
            ORDER BY id DESC
            """
        )
        rows = await cur.fetchall()
        return [dict(row) for row in rows]
    finally:
        await conn.close()


async def upsert_funnel(company: str, role: str, stage: str, notes: str = "") -> str:
    company = company.strip()
    role = role.strip()
    stage = stage.strip()
    notes = (notes or "").strip()
    last_contact = _today()

    conn = await _connect()
    try:
        cur = await conn.execute(
            "SELECT id FROM funnel WHERE LOWER(company) = LOWER(?) LIMIT 1",
            (company,),
        )
        row = await cur.fetchone()
        if row:
            await conn.execute(
                """
                UPDATE funnel
                SET role = ?, stage = ?, last_contact = ?, notes = ?
                WHERE id = ?
                """,
                (role, stage, last_contact, notes, row["id"]),
            )
            await conn.commit()
            return f"Воронка обновлена: {company} — {stage}"
        await conn.execute(
            """
            INSERT INTO funnel (company, role, stage, last_contact, notes)
            VALUES (?, ?, ?, ?, ?)
            """,
            (company, role, stage, last_contact, notes),
        )
        await conn.commit()
        return f"Воронка: добавлена {company} — {stage}"
    finally:
        await conn.close()


async def add_gap(topic: str, priority: str, notes: str = "") -> str:
    conn = await _connect()
    try:
        await conn.execute(
            """
            INSERT INTO gaps (topic, priority, status, notes)
            VALUES (?, ?, 'В работе', ?)
            """,
            (topic.strip(), priority.strip(), (notes or "").strip()),
        )
        await conn.commit()
        return f"Пробел добавлен: {topic} ({priority})"
    finally:
        await conn.close()


async def list_gaps(active_only: bool = False) -> list[dict[str, Any]]:
    conn = await _connect()
    try:
        sql = "SELECT id, topic, priority, status, notes FROM gaps"
        if active_only:
            sql += " WHERE status = 'В работе'"
        sql += " ORDER BY id DESC"
        cur = await conn.execute(sql)
        rows = await cur.fetchall()
        return [dict(row) for row in rows]
    finally:
        await conn.close()


async def save_daily_log(report: str, summary: str) -> str:
    conn = await _connect()
    try:
        await conn.execute(
            "INSERT INTO daily_log (date, report, summary) VALUES (?, ?, ?)",
            (_today(), report.strip(), summary.strip()),
        )
        await conn.commit()
        return "Вечерний отчёт сохранён"
    finally:
        await conn.close()


async def list_daily_logs(limit: int = 5) -> list[dict[str, Any]]:
    conn = await _connect()
    try:
        cur = await conn.execute(
            """
            SELECT id, date, report, summary
            FROM daily_log
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        )
        rows = await cur.fetchall()
        return [dict(row) for row in rows]
    finally:
        await conn.close()


async def append_chat_message(role: str, content: str) -> None:
    conn = await _connect()
    try:
        await conn.execute(
            "INSERT INTO chat_history (role, content, created_at) VALUES (?, ?, ?)",
            (role, content, _now_iso()),
        )
        await conn.commit()
    finally:
        await conn.close()


async def get_chat_history(limit: int = 8) -> list[dict[str, str]]:
    conn = await _connect()
    try:
        cur = await conn.execute(
            """
            SELECT role, content
            FROM chat_history
            ORDER BY id DESC
            LIMIT ?
            """,
            (limit,),
        )
        rows = await cur.fetchall()
        messages = [{"role": row["role"], "content": row["content"]} for row in rows]
        messages.reverse()
        return messages
    finally:
        await conn.close()


def list_skill_files() -> list[Path]:
    SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    return sorted(SKILLS_DIR.glob("*.md"))


def read_skill(filename: str) -> str:
    path = SKILLS_DIR / filename
    if not path.exists():
        return ""
    return path.read_text(encoding="utf-8")


def skill_is_stub(content: str) -> bool:
    return "# TODO:" in content


def write_skill(filename: str, content: str) -> bool:
    allowed = {path.name for path in list_skill_files()}
    if filename not in allowed and filename not in SKILL_FILES:
        return False
    SKILLS_DIR.mkdir(parents=True, exist_ok=True)
    (SKILLS_DIR / filename).write_text(content, encoding="utf-8")
    return True


def _fmt_rows(title: str, rows: list[dict[str, Any]], fields: tuple[str, ...]) -> str:
    if not rows:
        return f"{title}: пусто"
    lines = [f"{title}:"]
    for row in rows:
        parts = [f"{field}={row.get(field, '')}" for field in fields]
        lines.append("- " + "; ".join(parts))
    return "\n".join(lines)


async def get_db_context() -> str:
    resume = (await get_resume()) or "резюме не загружено"
    funnel = await list_funnel()
    open_funnel = [row for row in funnel if (row.get("stage") or "") != "Отказ"]
    gaps = await list_gaps(active_only=True)
    logs = await list_daily_logs(limit=5)

    resume_preview = resume.strip()
    if len(resume_preview) > 4000:
        resume_preview = resume_preview[:4000] + "\n...[резюме обрезано]"

    return "\n\n".join(
        [
            "=== КОНТЕКСТ ИЗ БД ===",
            f"Резюме:\n{resume_preview}",
            _fmt_rows(
                "Открытые вакансии",
                open_funnel,
                ("company", "role", "stage", "last_contact", "notes"),
            ),
            _fmt_rows(
                "Активные пробелы",
                gaps,
                ("topic", "priority", "status", "notes"),
            ),
            _fmt_rows(
                "Последние ретроспективы",
                logs,
                ("date", "summary", "report"),
            ),
        ]
    )


async def export_csv_files(export_dir: Path | None = None) -> list[Path]:
    target = Path(export_dir) if export_dir else EXPORTS_DIR
    target.mkdir(parents=True, exist_ok=True)

    tables = {
        "funnel": (
            "SELECT id, company, role, stage, last_contact, notes FROM funnel ORDER BY id",
            ("id", "company", "role", "stage", "last_contact", "notes"),
        ),
        "gaps": (
            "SELECT id, topic, priority, status, notes FROM gaps ORDER BY id",
            ("id", "topic", "priority", "status", "notes"),
        ),
        "daily_log": (
            "SELECT id, date, report, summary FROM daily_log ORDER BY id",
            ("id", "date", "report", "summary"),
        ),
    }

    paths: list[Path] = []
    conn = await _connect()
    try:
        for name, (sql, headers) in tables.items():
            path = target / f"{name}.csv"
            cur = await conn.execute(sql)
            rows = await cur.fetchall()
            with path.open("w", encoding="utf-8-sig", newline="") as fh:
                writer = csv.writer(fh, delimiter=";")
                writer.writerow(headers)
                for row in rows:
                    writer.writerow([row[header] if row[header] is not None else "" for header in headers])
            paths.append(path)
    finally:
        await conn.close()
    return paths


def backup_db_path() -> Path:
    return Path(DB_PATH)


# Keep BASE_DIR imported for tests that may patch paths relative to project.
__all__ = [
    "BASE_DIR",
    "TODO_STUB_PREFIX",
    "add_gap",
    "append_chat_message",
    "backup_db_path",
    "export_csv_files",
    "get_chat_history",
    "get_db_context",
    "get_resume",
    "init_storage",
    "list_daily_logs",
    "list_funnel",
    "list_gaps",
    "list_skill_files",
    "read_skill",
    "save_daily_log",
    "save_resume",
    "skill_is_stub",
    "upsert_funnel",
    "write_skill",
]
