# Render Mini-App Backend (структура app/)

Этот архив сделан так, чтобы **без правок** работал старт-командой Render:
`uvicorn app.main:app --host 0.0.0.0 --port $PORT`

## Render
- Build: `pip install -r requirements.txt`
- Start: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
- Disk: Mount `/var/data` (1–2GB)
- ENV: см. `.env.example` + твои BOT_TOKEN/URL/JWT_SECRET и т.д.
- DB_PATH: `/var/data/app.db`

## Проверка
Открой: `/health` → должен вернуть `OK`.
