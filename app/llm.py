from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from openai import APIConnectionError, APITimeoutError, AsyncOpenAI, OpenAIError

from app import database as db
from app.config import (
    CHAT_HISTORY_LIMIT,
    FUNNEL_STAGES,
    GAP_PRIORITIES,
    LLM_MAX_RETRIES,
    LLM_TIMEOUT,
    MAX_AGENT_ITERATIONS,
    MODEL_NAME,
    PROXYAPI_BASE_URL,
    PROXYAPI_KEY,
)

logger = logging.getLogger(__name__)

NETWORK_ERROR_MESSAGE = (
    "Не удалось связаться с моделью (сеть или ProxyAPI). "
    "Попробуйте ещё раз через минуту — данные в боте на месте."
)

TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "upsert_funnel",
            "description": (
                "Создать или обновить вакансию в воронке. "
                "Если компания уже есть (без учёта регистра) — обновляет этап и заметки."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "company": {"type": "string", "description": "Название компании"},
                    "role": {"type": "string", "description": "Роль / позиция"},
                    "stage": {
                        "type": "string",
                        "enum": list(FUNNEL_STAGES),
                        "description": "Этап воронки",
                    },
                    "notes": {"type": "string", "description": "Заметки по вакансии"},
                },
                "required": ["company", "role", "stage"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_gap",
            "description": "Добавить тему-пробел в знаниях или навыках.",
            "parameters": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string", "description": "Тема пробела"},
                    "priority": {
                        "type": "string",
                        "enum": list(GAP_PRIORITIES),
                        "description": "Приоритет",
                    },
                    "notes": {"type": "string", "description": "Комментарий"},
                },
                "required": ["topic", "priority"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_daily_log",
            "description": "Сохранить вечерний отчёт и краткую выжимку дня.",
            "parameters": {
                "type": "object",
                "properties": {
                    "report": {"type": "string", "description": "Полный отчёт"},
                    "summary": {"type": "string", "description": "Краткая выжимка"},
                },
                "required": ["report", "summary"],
            },
        },
    },
]

_client: AsyncOpenAI | None = None


def get_client() -> AsyncOpenAI:
    global _client
    if _client is None:
        _client = AsyncOpenAI(
            base_url=PROXYAPI_BASE_URL,
            api_key=PROXYAPI_KEY,
            max_retries=LLM_MAX_RETRIES,
            timeout=LLM_TIMEOUT,
        )
    return _client


def detect_skill(text: str, forced_skill: str | None = None) -> str:
    if forced_skill:
        return forced_skill

    lowered = (text or "").lower()
    if any(token in lowered for token in ("резюме", "отклик", "resume", "cv")):
        return "resume_review.md"
    if any(token in lowered for token in ("нетворкинг", "сообщение", "networking")):
        return "networking.md"
    if any(token in lowered for token in ("итоги дня", "итог дня", "ретро")):
        return "evening_retro.md"
    return "interview_prep.md"


def _build_system_prompt(skill_name: str, db_context: str) -> str:
    persona = db.read_skill("base_persona.md")
    skill = db.read_skill(skill_name)
    return (
        f"{persona.strip()}\n\n"
        f"=== АКТИВНЫЙ НАВЫК: {skill_name} ===\n"
        f"{skill.strip()}\n\n"
        f"{db_context.strip()}\n\n"
        "Если пользователь сообщает факты о вакансиях, пробелах или итоге дня — "
        "вызови соответствующие инструменты. После инструментов дай полезный ответ."
    )


async def execute_tool(name: str, arguments: dict[str, Any] | str | None) -> str:
    if isinstance(arguments, str):
        try:
            arguments = json.loads(arguments or "{}")
        except json.JSONDecodeError:
            return "Ошибка: аргументы инструмента не являются JSON."
    args = arguments or {}

    try:
        if name == "upsert_funnel":
            return await db.upsert_funnel(
                company=str(args.get("company", "")),
                role=str(args.get("role", "")),
                stage=str(args.get("stage", "")),
                notes=str(args.get("notes", "")),
            )
        if name == "add_gap":
            return await db.add_gap(
                topic=str(args.get("topic", "")),
                priority=str(args.get("priority", "")),
                notes=str(args.get("notes", "")),
            )
        if name == "save_daily_log":
            return await db.save_daily_log(
                report=str(args.get("report", "")),
                summary=str(args.get("summary", "")),
            )
        return f"Неизвестный инструмент: {name}"
    except Exception as exc:  # noqa: BLE001 — инструмент не должен ронять цикл агента
        logger.exception("Tool %s failed", name)
        return f"Ошибка выполнения {name}: {exc}"


def _message_to_dict(message: Any) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "role": message.role,
        "content": message.content or "",
    }
    tool_calls = getattr(message, "tool_calls", None)
    if tool_calls:
        payload["tool_calls"] = [
            {
                "id": call.id,
                "type": "function",
                "function": {
                    "name": call.function.name,
                    "arguments": call.function.arguments or "{}",
                },
            }
            for call in tool_calls
        ]
    return payload


async def ask_mentor(user_text: str, forced_skill: str | None = None) -> str:
    skill_name = detect_skill(user_text, forced_skill=forced_skill)
    db_context = await db.get_db_context()
    history = await db.get_chat_history(limit=CHAT_HISTORY_LIMIT)

    messages: list[dict[str, Any]] = [
        {"role": "system", "content": _build_system_prompt(skill_name, db_context)}
    ]
    for item in history:
        role = item["role"] if item["role"] in {"user", "assistant"} else "user"
        messages.append({"role": role, "content": item["content"]})
    messages.append({"role": "user", "content": user_text})

    final_text = NETWORK_ERROR_MESSAGE
    try:
        client = get_client()
        for _ in range(MAX_AGENT_ITERATIONS):
            response = await client.chat.completions.create(
                model=MODEL_NAME,
                messages=messages,
                tools=TOOLS,
                tool_choice="auto",
            )
            choice = response.choices[0].message
            tool_calls = choice.tool_calls or []
            if not tool_calls:
                final_text = (choice.content or "").strip() or "Модель вернула пустой ответ."
                break

            messages.append(_message_to_dict(choice))
            for call in tool_calls:
                result = await execute_tool(call.function.name, call.function.arguments)
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": call.id,
                        "content": result,
                    }
                )
            final_text = (choice.content or "").strip() or "Инструменты выполнены, формирую ответ..."
        else:
            follow_up = await client.chat.completions.create(
                model=MODEL_NAME,
                messages=messages,
            )
            final_text = (follow_up.choices[0].message.content or "").strip() or final_text
    except (APIConnectionError, APITimeoutError, OpenAIError, OSError):
        logger.exception("LLM request failed")
        final_text = NETWORK_ERROR_MESSAGE
    except Exception:
        logger.exception("Unexpected LLM error")
        final_text = NETWORK_ERROR_MESSAGE

    await db.append_chat_message("user", user_text)
    await db.append_chat_message("assistant", final_text)
    return final_text


async def transcribe_voice(file_path: str | Path) -> str:
    path = Path(file_path)
    try:
        client = get_client()
        with path.open("rb") as audio:
            result = await client.audio.transcriptions.create(
                model="whisper-1",
                file=audio,
            )
        return (getattr(result, "text", None) or str(result)).strip()
    except (APIConnectionError, APITimeoutError, OpenAIError, OSError):
        logger.exception("Whisper request failed")
        return ""
    except Exception:
        logger.exception("Unexpected Whisper error")
        return ""
