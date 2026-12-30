# AI Карьерный Ментор

Автономный AI-агент для карьерного сопровождения и системного поиска работы. Помогает системно вести воронку вакансий, адаптировать резюме, выявлять пробелы по итогам интервью и фокусироваться на приоритетах через утреннее планирование и вечернюю ретроспективу. 

Обладает долгосрочной памятью (SQLite + профиль из PDF-резюме), работает по расписанию (утренний фокус, вечернее ретро, автобэкапы) и умеет обновлять собственные навыки с автоматической синхронизацией в GitHub. Легко адаптируется под любую специализацию путем замены .md-файлов в папке skills/.

## Стек

Python 3.11+, aiogram 3.15, AsyncOpenAI через ProxyAPI, aiosqlite, APScheduler, pypdf.

## Деплой на Linux VPS (systemd)

1. Скопируйте проект, например в `/opt/career-mentor-agent`.
2. Создайте venv, поставьте зависимости, положите `.env` рядом с `main.py`.
3. Unit-файл `/etc/systemd/system/career-mentor-agent.service`:

```ini
[Unit]
Description=Career Mentor agent with Telegram integration
After=network.target

[Service]
Type=simple
User=www-data
WorkingDirectory=/opt/career-mentor-agent
Environment=PYTHONUNBUFFERED=1
ExecStart=/opt/career-mentor-agent/venv/bin/python /opt/career-mentor-agent/main.py
Restart=always
RestartSec=5

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now career-mentor-agent
sudo journalctl -u career-mentor-agent -f
```

Cron (Europe/Moscow): будни 09:30 — утренний план, будни 20:30 — напоминание об итогах, ежедневно 23:00 — бэкап `mentor.db` в Telegram.

## Локальный запуск

```bash
python3.11 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Заполните `.env`:

- `BOT_TOKEN` — токен от [@BotFather](https://t.me/BotFather)
- `ADMIN_CHAT_ID` — ваш числовой Telegram ID (бот отвечает только владельцу)
- `PROXYAPI_KEY` — ключ [ProxyAPI](https://proxyapi.ru)
- `MODEL_NAME` — модель, например `gpt-4o`

```bash
python main.py
```

Команды: `/start`, `/morning`, `/evening`, `/funnel`, `/skills`, `/export`.  
PDF-резюме сохраняется в профиль. `.md` с именем навыка (`resume_review.md` и т.д.) перезаписывает файл в `skills/`, затем бот коммитит этот файл и пушит его в `origin`. На машине, где запущен бот, нужен доступ на запись в GitHub (SSH-ключ или `gh auth`).

Тесты:

```bash
pytest
```
