import os
import json
from typing import Optional, Dict, Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
import httpx
import aiosqlite
from dotenv import load_dotenv

load_dotenv()

# --- ENV ---
APIFREE_API_KEY = os.getenv("APIFREE_API_KEY", "")
APIFREE_BASE_URL = os.getenv("APIFREE_BASE_URL", "https://api.skycoding.ai").rstrip("/")
APIFREE_HTTP_TIMEOUT_SEC = int(os.getenv("APIFREE_HTTP_TIMEOUT_SEC", "180"))

IMAGE_TIMEOUT_SEC = int(os.getenv("IMAGE_TIMEOUT_SEC", "3600"))
IMAGE_POLL_SEC = int(os.getenv("IMAGE_POLL_SEC", "5"))
VIDEO_TIMEOUT_SEC = int(os.getenv("VIDEO_TIMEOUT_SEC", "7200"))
VIDEO_POLL_SEC = int(os.getenv("VIDEO_POLL_SEC", "8"))

DEFAULT_CHAT_MODEL = os.getenv("DEFAULT_CHAT_MODEL", "openai/gpt-5.2")
GROK_CHAT_MODEL = os.getenv("GROK_CHAT_MODEL", "xai/grok-4")
DEFAULT_IMAGE_MODEL = os.getenv("DEFAULT_IMAGE_MODEL", "google/nano-banana-pro")
DEFAULT_VIDEO_MODEL = os.getenv("DEFAULT_VIDEO_MODEL", "klingai/kling-v2.6/pro/image-to-video")

DB_PATH = os.getenv("DB_PATH", "/var/data/app.db")

BOT_TOKEN = os.getenv("BOT_TOKEN", "")
PUBLIC_BASE_URL = os.getenv("PUBLIC_BASE_URL", "https://guurenko-ai.onrender.com").rstrip("/")


# --- APP ---
app = FastAPI(title="Mini App Backend", version="1.0.0")
app.mount("/static", StaticFiles(directory="web"), name="static")


# --- helpers ---
def read_index_html() -> str:
    with open(os.path.join("web", "index.html"), "r", encoding="utf-8") as f:
        return f.read()


# --- DB ---
async def init_db():
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    async with aiosqlite.connect(DB_PATH) as db:
        await db.execute("""
            CREATE TABLE IF NOT EXISTS jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                type TEXT NOT NULL,
                status TEXT NOT NULL,
                model TEXT,
                request_json TEXT,
                result_json TEXT,
                created_at TEXT DEFAULT (datetime('now')),
                updated_at TEXT DEFAULT (datetime('now'))
            )
        """)
        await db.execute("""
            CREATE TABLE IF NOT EXISTS logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                level TEXT NOT NULL,
                message TEXT NOT NULL,
                meta_json TEXT,
                created_at TEXT DEFAULT (datetime('now'))
            )
        """)
        await db.commit()


async def log(level: str, message: str, meta: Optional[Dict[str, Any]] = None):
    try:
        async with aiosqlite.connect(DB_PATH) as db:
            await db.execute(
                "INSERT INTO logs(level, message, meta_json) VALUES (?,?,?)",
                (level, message, json.dumps(meta or {}, ensure_ascii=False)),
            )
            await db.commit()
    except Exception:
        pass


# --- API FREE ---
async def apifree_post(endpoint: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    if not APIFREE_API_KEY:
        raise HTTPException(status_code=500, detail="APIFREE_API_KEY не задан")

    url = f"{APIFREE_BASE_URL}{endpoint}"
    headers = {"Authorization": f"Bearer {APIFREE_API_KEY}"}

    timeout = httpx.Timeout(APIFREE_HTTP_TIMEOUT_SEC)
    async with httpx.AsyncClient(timeout=timeout) as client:
        r = await client.post(url, json=payload, headers=headers)
        try:
            data = r.json()
        except Exception:
            data = {"raw": r.text}

    if r.status_code >= 400:
        await log("error", "apifree error", {"status": r.status_code, "endpoint": endpoint, "resp": data})
        raise HTTPException(status_code=r.status_code, detail=data.get("error") or data.get("message") or data)

    return data


# --- STARTUP ---
@app.on_event("startup")
async def _startup():
    await init_db()
    await log("info", "startup", {"db": DB_PATH, "base_url": APIFREE_BASE_URL})


# --- HEALTH ---
@app.get("/health")
async def health():
    return "OK"


# --- UI routes ---
@app.get("/", response_class=HTMLResponse)
async def home():
    return read_index_html()


# алиас, чтобы Telegram не ловил 404 на /webapp/
@app.get("/webapp/", response_class=HTMLResponse)
async def webapp():
    return read_index_html()


# favicon (чтобы не было 404)
@app.get("/favicon.ico")
async def favicon():
    # если нет иконки — просто редирект на static (можешь потом добавить файл)
    return RedirectResponse(url="/static/favicon.ico")


# --- TELEGRAM WEBHOOK ---
@app.post("/telegram/webhook/hook")
async def telegram_webhook_hook(req: Request):
    update = await req.json()

    message = update.get("message") or update.get("edited_message") or {}
    text = (message.get("text") or "").strip()
    chat = message.get("chat") or {}
    chat_id = chat.get("id")

    if not chat_id:
        return {"ok": True}

    # /start
    if text.startswith("/start"):
        if not BOT_TOKEN:
            raise HTTPException(status_code=500, detail="BOT_TOKEN не задан")

        miniapp_url = PUBLIC_BASE_URL  # важно: именно твой домен Render

        payload = {
            "chat_id": chat_id,
            "text": "Привет! Открывай Mini App 👇",
            "reply_markup": {
                "inline_keyboard": [[
                    {"text": "Открыть Mini App", "web_app": {"url": miniapp_url}}
                ]]
            }
        }

        async with httpx.AsyncClient(timeout=30) as client:
            await client.post(
                f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
                json=payload
            )

    return {"ok": True}


# --- API: CHAT ---
@app.post("/api/chat")
async def api_chat(body: Dict[str, Any]):
    message = (body or {}).get("message", "")
    model = (body or {}).get("model") or DEFAULT_CHAT_MODEL
    provider = (body or {}).get("provider")
    if provider == "grok":
        model = GROK_CHAT_MODEL

    if not message:
        raise HTTPException(status_code=400, detail="message пустой")

    payload = {"model": model, "messages": [{"role": "user", "content": message}]}
    data = await apifree_post("/v1/chat/completions", payload)

    text_out = None
    try:
        text_out = data["choices"][0]["message"]["content"]
    except Exception:
        pass

    return {"model": model, "text": text_out, "raw": data}


# --- API: IMAGE ---
@app.post("/api/image")
async def api_image(body: Dict[str, Any]):
    prompt = (body or {}).get("prompt", "")
    model = (body or {}).get("model") or DEFAULT_IMAGE_MODEL
    if not prompt:
        raise HTTPException(status_code=400, detail="prompt пустой")

    create_payload = {"model": model, "prompt": prompt}
    create = await apifree_post("/v1/images/generations", create_payload)

    url = None
    if isinstance(create.get("data"), list) and create["data"]:
        url = create["data"][0].get("url")
    url = create.get("url") or url

    return {"model": model, "url": url, "raw": create}


# --- API: VIDEO ---
@app.post("/api/video")
async def api_video(body: Dict[str, Any]):
    prompt = (body or {}).get("prompt", "")
    model = (body or {}).get("model") or DEFAULT_VIDEO_MODEL
    if not prompt:
        raise HTTPException(status_code=400, detail="prompt пустой")

    create_payload = {"model": model, "prompt": prompt}
    create = await apifree_post("/v1/videos/generations", create_payload)

    url = create.get("url")
    return {"model": model, "url": url, "raw": create}


# --- API: MUSIC ---
@app.post("/api/music")
async def api_music(body: Dict[str, Any]):
    lyrics = (body or {}).get("lyrics", "")
    style = (body or {}).get("style")
    if not lyrics:
        raise HTTPException(status_code=400, detail="lyrics пустой")

    payload = {"lyrics": lyrics}
    if style:
        payload["style"] = style

    data = await apifree_post("/v1/music/generations", payload)
    url = data.get("url")
    return {"url": url, "raw": data}
