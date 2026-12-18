from __future__ import annotations

import logging
import tempfile
from pathlib import Path
from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware, F, Router
from aiogram.filters import Command
from aiogram.types import FSInputFile, Message, TelegramObject
from pypdf import PdfReader

from app.config import ADMIN_CHAT_ID, SKILL_FILES, TELEGRAM_CHUNK_SIZE
from app import database as db
from app.llm import ask_mentor, transcribe_voice
from app.skill_repo import publish_skill_async

logger = logging.getLogger(__name__)
router = Router()

HELP_TEXT = (
    "AI Карьерный Ментор — персональный бот для трека QA Lead / Head of QA.\n\n"
    "Команды:\n"
    "/start — справка\n"
    "/morning — утренний план\n"
    "/evening — приглашение к итогам дня\n"
    "/funnel — текущая воронка\n"
    "/skills — статус промптов в skills/\n"
    "/export — выгрузить funnel, gaps, daily_log в CSV\n\n"
    "Можно писать текстом, присылать голосовые, PDF-резюме или .md навык."
)


class AdminOnlyMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        user = getattr(event, "from_user", None)
        if user is None or user.id != ADMIN_CHAT_ID:
            return None
        return await handler(event, data)


async def send_long_message(message: Message, text: str) -> None:
    payload = (text or "").strip() or "Пустой ответ."
    if len(payload) <= TELEGRAM_CHUNK_SIZE:
        await message.answer(payload)
        return

    start = 0
    length = len(payload)
    while start < length:
        end = min(start + TELEGRAM_CHUNK_SIZE, length)
        if end < length:
            split_at = payload.rfind("\n", start, end)
            if split_at <= start:
                split_at = payload.rfind(" ", start, end)
            if split_at > start:
                end = split_at
        chunk = payload[start:end].strip()
        if chunk:
            await message.answer(chunk)
        start = end if end > start else start + TELEGRAM_CHUNK_SIZE


def _extract_pdf_text(path: Path) -> str:
    reader = PdfReader(str(path))
    pages = []
    for page in reader.pages:
        pages.append(page.extract_text() or "")
    return "\n".join(pages).strip()


@router.message(Command("start"))
async def cmd_start(message: Message) -> None:
    await message.answer(HELP_TEXT)


@router.message(Command("morning"))
async def cmd_morning(message: Message) -> None:
    await message.answer("Собираю утренний план...")
    reply = await ask_mentor(
        "Составь утренний план на сегодня с учётом воронки, пробелов и следующих шагов.",
        forced_skill="morning_plan.md",
    )
    await send_long_message(message, reply)


@router.message(Command("evening"))
async def cmd_evening(message: Message) -> None:
    await message.answer(
        "Подведи итоги дня: что сделал, какие были собеседования/отклики, "
        "что узнал и какие пробелы всплыли. Можно текстом или голосом."
    )


@router.message(Command("funnel"))
async def cmd_funnel(message: Message) -> None:
    rows = await db.list_funnel()
    if not rows:
        await message.answer("Воронка пустая. Напиши, куда откликнулся — занесу в БД.")
        return

    lines = ["Воронка вакансий:"]
    for row in rows:
        notes = f"\n   заметки: {row['notes']}" if row.get("notes") else ""
        lines.append(
            f"• {row['company']} — {row['role']}\n"
            f"   этап: {row['stage']} | контакт: {row['last_contact']}{notes}"
        )
    await send_long_message(message, "\n\n".join(lines))


@router.message(Command("skills"))
async def cmd_skills(message: Message) -> None:
    files = db.list_skill_files()
    if not files:
        await message.answer("В skills/ нет .md файлов.")
        return

    lines = ["Навыки:"]
    for path in files:
        content = path.read_text(encoding="utf-8")
        status = "🟡 Заглушка" if db.skill_is_stub(content) else "✅ Наполнен"
        lines.append(f"{status} — {path.name}")
    await message.answer("\n".join(lines))


@router.message(Command("export"))
async def cmd_export(message: Message) -> None:
    paths = await db.export_csv_files()
    if not paths:
        await message.answer("Нечего выгружать.")
        return
    for path in paths:
        await message.answer_document(FSInputFile(path), caption=path.name)


@router.message(F.document)
async def on_document(message: Message) -> None:
    document = message.document
    if document is None or not document.file_name:
        await message.answer("Не вижу имени файла.")
        return

    filename = document.file_name
    suffix = Path(filename).suffix.lower()
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(prefix="temp_", suffix=suffix, delete=False) as tmp:
            tmp_path = Path(tmp.name)
        await message.bot.download(document, destination=tmp_path)

        if suffix == ".pdf":
            text = _extract_pdf_text(tmp_path)
            if not text:
                await message.answer("Не удалось извлечь текст из PDF.")
                return
            await db.save_resume(text)
            await message.answer("Резюме обновлено в профиле (profile.key=resume).")
            return

        if suffix == ".md":
            skill_name = Path(filename).name
            if skill_name not in SKILL_FILES:
                await message.answer(
                    "Этот .md не совпадает с файлами в skills/. "
                    f"Ожидаю одно из: {', '.join(SKILL_FILES)}"
                )
                return
            content = tmp_path.read_text(encoding="utf-8")
            db.write_skill(skill_name, content)
            published = await publish_skill_async(skill_name)
            await message.answer(f"Навык {skill_name} записан в skills/.\n{published}")
            return

        await message.answer("Поддерживаются только PDF-резюме и .md навыки.")
    except Exception:
        logger.exception("Document handling failed")
        await message.answer("Не удалось обработать файл. Проверьте формат и попробуйте снова.")
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


@router.message(F.voice)
async def on_voice(message: Message) -> None:
    voice = message.voice
    if voice is None:
        return

    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(prefix="temp_", suffix=".ogg", delete=False) as tmp:
            tmp_path = Path(tmp.name)
        await message.bot.download(voice, destination=tmp_path)
        transcript = await transcribe_voice(tmp_path)
        if not transcript:
            await message.answer("Не удалось распознать голос. Напишите текстом или повторите запись.")
            return
        await message.answer(f"Распознано:\n{transcript}")
        reply = await ask_mentor(transcript)
        await send_long_message(message, reply)
    except Exception:
        logger.exception("Voice handling failed")
        await message.answer("Ошибка обработки голосового сообщения.")
    finally:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)


@router.message(F.text)
async def on_text(message: Message) -> None:
    text = (message.text or "").strip()
    if not text:
        return
    reply = await ask_mentor(text)
    await send_long_message(message, reply)
