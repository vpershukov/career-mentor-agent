from __future__ import annotations

import csv
from pathlib import Path

import pytest

from app import database as db
from app.config import SKILL_FILES
from app.database import TODO_STUB_PREFIX
from app.llm import execute_tool


@pytest.fixture
async def storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "mentor.db")
    monkeypatch.setattr(db, "SKILLS_DIR", tmp_path / "skills")
    monkeypatch.setattr(db, "EXPORTS_DIR", tmp_path / "exports")
    await db.init_storage()
    return tmp_path


async def test_init_storage_creates_tables_and_skill_stubs(storage: Path) -> None:
    skills_dir = storage / "skills"
    assert skills_dir.is_dir()
    for name in SKILL_FILES:
        path = skills_dir / name
        assert path.exists()
        content = path.read_text(encoding="utf-8")
        assert content.startswith(TODO_STUB_PREFIX)

    original = (skills_dir / "base_persona.md").read_text(encoding="utf-8")
    (skills_dir / "base_persona.md").write_text("custom persona\n", encoding="utf-8")
    await db.init_storage()
    assert (skills_dir / "base_persona.md").read_text(encoding="utf-8") == "custom persona\n"
    assert original != "custom persona\n"

    conn = await db._connect()
    try:
        cur = await conn.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {row[0] for row in await cur.fetchall()}
    finally:
        await conn.close()

    assert {"profile", "funnel", "gaps", "daily_log", "chat_history"} <= tables


async def test_execute_tool_upsert_funnel_insert_and_update(storage: Path) -> None:
    created = await execute_tool(
        "upsert_funnel",
        {
            "company": "Acme",
            "role": "QA Lead",
            "stage": "Отклик",
            "notes": "первый контакт",
        },
    )
    assert "добавлена" in created.lower() or "Acme" in created

    updated = await execute_tool(
        "upsert_funnel",
        {
            "company": "acme",
            "role": "Head of QA",
            "stage": "Скрининг",
            "notes": "созвон в четверг",
        },
    )
    assert "обновлена" in updated.lower() or "acme" in updated.lower()

    rows = await db.list_funnel()
    assert len(rows) == 1
    assert rows[0]["company"].lower() == "acme"
    assert rows[0]["role"] == "Head of QA"
    assert rows[0]["stage"] == "Скрининг"
    assert rows[0]["notes"] == "созвон в четверг"


async def test_execute_tool_add_gap_and_save_daily_log(storage: Path) -> None:
    gap_msg = await execute_tool(
        "add_gap",
        {"topic": "Test strategy", "priority": "High", "notes": "для финала"},
    )
    assert "Test strategy" in gap_msg

    gaps = await db.list_gaps()
    assert len(gaps) == 1
    assert gaps[0]["topic"] == "Test strategy"
    assert gaps[0]["priority"] == "High"
    assert gaps[0]["status"] == "В работе"

    log_msg = await execute_tool(
        "save_daily_log",
        {"report": "Сделал отклик в Acme", "summary": "Отклик + пробел по стратегии"},
    )
    assert "сохран" in log_msg.lower()

    logs = await db.list_daily_logs()
    assert len(logs) == 1
    assert logs[0]["report"] == "Сделал отклик в Acme"
    assert logs[0]["summary"] == "Отклик + пробел по стратегии"


async def test_save_resume_and_export_csv(storage: Path) -> None:
    await db.save_resume("Senior QA Lead, 10 years")
    assert await db.get_resume() == "Senior QA Lead, 10 years"

    await db.upsert_funnel("Beta", "QA Lead", "Финал", "кейс-стади")
    await db.add_gap("Hiring loop", "Medium", "")
    await db.save_daily_log("День подготовки", "Повторил STAR")

    paths = await db.export_csv_files()
    names = {path.name for path in paths}
    assert names == {"funnel.csv", "gaps.csv", "daily_log.csv"}

    funnel_path = next(path for path in paths if path.name == "funnel.csv")
    with funnel_path.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.reader(fh, delimiter=";"))
    assert rows[0] == ["id", "company", "role", "stage", "last_contact", "notes"]
    assert any(row[1] == "Beta" and row[3] == "Финал" for row in rows[1:])

    raw = funnel_path.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")

    context = await db.get_db_context()
    assert "Senior QA Lead" in context
    assert "Beta" in context
    assert "Hiring loop" in context
    assert "Повторил STAR" in context
