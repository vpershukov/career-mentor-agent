from __future__ import annotations

import asyncio
import logging
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.types import FSInputFile
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from app.config import ADMIN_CHAT_ID, BOT_TOKEN, PROXY_URL, TIMEZONE, require_runtime_config
from app.database import backup_db_path, init_storage
from app.handlers import AdminOnlyMiddleware, router
from app.llm import ask_mentor

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


async def send_morning_plan(bot: Bot) -> None:
    try:
        text = await ask_mentor(
            "Составь утренний план на сегодня: приоритеты по воронке, пробелам и подготовке.",
            forced_skill="morning_plan.md",
        )
        await _send_chunks(bot, text)
    except Exception:
        logger.exception("Morning cron failed")
        await bot.send_message(ADMIN_CHAT_ID, "Не удалось собрать утренний план. Запустите /morning вручную.")


async def send_evening_reminder(bot: Bot) -> None:
    try:
        await bot.send_message(
            ADMIN_CHAT_ID,
            "Напоминание: подведи итоги дня. Можно текстом, голосом или командой /evening.",
        )
    except Exception:
        logger.exception("Evening reminder failed")


async def send_db_backup(bot: Bot) -> None:
    path = backup_db_path()
    try:
        if not path.exists():
            await bot.send_message(ADMIN_CHAT_ID, "Бэкап не отправлен: mentor.db ещё не создан.")
            return
        await bot.send_document(
            ADMIN_CHAT_ID,
            FSInputFile(path),
            caption="Ежедневный бэкап mentor.db",
        )
    except Exception:
        logger.exception("DB backup failed")
        await bot.send_message(ADMIN_CHAT_ID, "Не удалось отправить бэкап mentor.db.")


async def _send_chunks(bot: Bot, text: str, chunk_size: int = 4000) -> None:
    payload = (text or "").strip() or "Пустой ответ."
    for start in range(0, len(payload), chunk_size):
        await bot.send_message(ADMIN_CHAT_ID, payload[start : start + chunk_size])


def setup_scheduler(bot: Bot) -> AsyncIOScheduler:
    tz = ZoneInfo(TIMEZONE)
    scheduler = AsyncIOScheduler(timezone=tz)
    scheduler.add_job(
        send_morning_plan,
        CronTrigger(day_of_week="mon-fri", hour=9, minute=30, timezone=tz),
        args=[bot],
        id="morning_plan",
        replace_existing=True,
    )
    scheduler.add_job(
        send_evening_reminder,
        CronTrigger(day_of_week="mon-fri", hour=20, minute=30, timezone=tz),
        args=[bot],
        id="evening_reminder",
        replace_existing=True,
    )
    scheduler.add_job(
        send_db_backup,
        CronTrigger(hour=23, minute=0, timezone=tz),
        args=[bot],
        id="daily_backup",
        replace_existing=True,
    )
    return scheduler


async def main() -> None:
    require_runtime_config()
    await init_storage()

    session = AiohttpSession(proxy=PROXY_URL) if PROXY_URL else None
    bot = Bot(token=BOT_TOKEN, session=session)
    dp = Dispatcher()
    router.message.middleware(AdminOnlyMiddleware())
    dp.include_router(router)

    scheduler = setup_scheduler(bot)
    scheduler.start()
    logger.info("Scheduler started (Europe/Moscow)")

    try:
        await dp.start_polling(bot)
    finally:
        scheduler.shutdown(wait=False)
        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
