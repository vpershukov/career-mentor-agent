from __future__ import annotations

import asyncio
import os
import subprocess
from urllib.parse import urlparse

from app.config import BASE_DIR, SKILL_FILES

_GIT_IDENTITY = {
    "GIT_AUTHOR_NAME": "qa-mentor-bot",
    "GIT_AUTHOR_EMAIL": "qa-mentor-bot@users.noreply.github.com",
    "GIT_COMMITTER_NAME": "qa-mentor-bot",
    "GIT_COMMITTER_EMAIL": "qa-mentor-bot@users.noreply.github.com",
}


def _run_git(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=BASE_DIR,
        env={**os.environ, **_GIT_IDENTITY},
        capture_output=True,
        text=True,
        check=False,
    )


def _github_blob_url(remote: str, filename: str) -> str:
    cleaned = remote.strip().removesuffix(".git")
    if cleaned.startswith("git@github.com:"):
        cleaned = "https://github.com/" + cleaned.split(":", 1)[1]
    elif cleaned.startswith("ssh://git@github.com/"):
        cleaned = "https://github.com/" + cleaned.removeprefix("ssh://git@github.com/")
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return cleaned
    return f"{cleaned}/blob/main/skills/{filename}"


def publish_skill(filename: str) -> str:
    if filename not in SKILL_FILES or "/" in filename or ".." in filename:
        return "Файл навыка сохранён локально. В GitHub его не отправил: недопустимое имя."

    rel = f"skills/{filename}"
    if not (BASE_DIR / rel).is_file():
        return "Файл навыка не найден на диске."
    if not (BASE_DIR / ".git").exists():
        return "Файл сохранён в skills/. Это не git-репозиторий, на GitHub он не ушёл."

    added = _run_git(["add", "--", rel])
    if added.returncode != 0:
        return f"Файл сохранён в skills/. git add не прошёл: {(added.stderr or added.stdout).strip()}"

    unchanged = _run_git(["diff", "--cached", "--quiet", "--", rel])
    if unchanged.returncode == 0:
        return "Текст совпадает с последним коммитом, на GitHub уже эта версия."

    committed = _run_git(["commit", "-m", f"Update skill {filename}"])
    if committed.returncode != 0:
        detail = (committed.stderr or committed.stdout).strip()
        return f"Файл сохранён в skills/. Коммит не создан: {detail}"

    pushed = _run_git(["push", "origin", "HEAD"])
    if pushed.returncode != 0:
        detail = (pushed.stderr or pushed.stdout).strip()
        return f"Навык закоммичен локально, push на GitHub не прошёл: {detail}"

    remote = _run_git(["remote", "get-url", "origin"])
    url = _github_blob_url(remote.stdout, filename)
    return f"Навык на GitHub: {url}"


async def publish_skill_async(filename: str) -> str:
    return await asyncio.to_thread(publish_skill, filename)
