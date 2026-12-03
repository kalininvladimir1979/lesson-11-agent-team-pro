import json
import os
import re
import secrets
import time
from typing import Literal
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import domain as d
from .demo import DemoDispatch, WORKSPACE_COOKIE, demo_enabled
from .ops import ops_routes, vault_reader
from .providers import Providers
from .setup import ACCOUNTS, initialize
from .store import ROOT, Store, config, dumps, local_key, password_hash, password_ok, record
from .workflow import PRIVATE_TEXT, Workflow

SESSIONS = {surface: "lesson11_" + surface for surface in ("client", "adminvk", "dev")}
GUEST = "lesson11_guest"
MAX_AGE = 12 * 3600
DUMMY_HASH = password_hash(uuid4().hex)


class Login(BaseModel):
    login: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=160)
    pending_chat: str | None = Field(default=None, max_length=32)


class DemoLogin(BaseModel):
    login: str | None = Field(default=None, max_length=64)
    pending_chat: str | None = Field(default=None, max_length=32)


class DemoSetting(BaseModel):
    enabled: bool


class Preferences(BaseModel):
    topic: str = Field(default="", max_length=150)
    time: str = Field(default="", max_length=150)
    signature: bool = False


class Message(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    preferences: Preferences | None = None


class Control(BaseModel):
    action: Literal["grant", "decline", "request", "revoke", "retry", "contract"]
    contract: str | None = Field(default=None, max_length=45)
    offer: str | None = Field(default=None, max_length=64)


class DraftEdit(BaseModel):
    text: str = Field(min_length=1, max_length=6000)


def create_app(db_path=None, providers=None, cipher=None, *, demo=False, workflow_type=Workflow):
    store = Store(db_path or os.getenv("LESSON_DB", str(ROOT / ".local/lesson.sqlite")))
    providers = providers if providers is not None else Providers()
    cipher = local_key() if cipher is None else cipher
    workflow = workflow_type(store, providers, vault_reader(cipher))
    names = {surface: name + ("_demo" if demo else "") for surface, name in SESSIONS.items()}
    guest_name = GUEST + ("_demo" if demo else "")
    app = FastAPI(title="Помощник учебного центра", docs_url=None, redoc_url=None, openapi_url=None)
    app.state.store = store

    def cookie(response, name, token, request):
        response.set_cookie(name, token, max_age=MAX_AGE, httponly=True, samesite="strict", secure=request.url.scheme == "https")

    def actor(request, surface="client"):
        token = request.cookies.get(names.get(surface, ""))
        if token:
            with store.db() as db:
                user = db.execute("SELECT u.id,u.login,u.name,u.role,u.training FROM sessions s JOIN users u ON u.id=s.user_id "
                                  "WHERE s.token=? AND s.expires>?", (token, int(time.time()))).fetchone()
                if user:
                    return dict(user) | {"token": token}
        return {"role": "guest", "token": request.state.guest}

    @app.middleware("http")
    async def protect(request, call_next):
        guest = request.cookies.get(guest_name, "")
        request.state.guest = guest if re.fullmatch(r"[0-9a-f]{32}", guest) else uuid4().hex
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            if (request.headers.get("x-lesson-client") != "1"
                    or (origin and origin != f"{request.url.scheme}://{request.url.netloc}")):
                return JSONResponse({"detail": "Запрос не прошёл проверку источника."}, status_code=403)
            size = request.headers.get("content-length")
            if size and size.isdecimal() and int(size) > 130000:
                return JSONResponse({"detail": "Слишком большой запрос."}, status_code=413)
        response = await call_next(request)
        if not guest or guest != request.state.guest:
            cookie(response, guest_name, request.state.guest, request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self'; script-src 'self'; img-src 'self' data:; frame-ancestors 'self'; base-uri 'none'; form-action 'self'"
        return response

    @app.exception_handler(RequestValidationError)
    def validation_error(request, exc):
        errors = [".".join(map(str, err["loc"][1:])) for err in exc.errors()]
        return JSONResponse({"detail": "Проверьте параметры запроса. " + ", ".join(errors)}, status_code=422)

    @app.get("/")
    @app.get("/adminvk")
    @app.get("/dev")
    @app.get("/document/{code}/{version}")
    def shell():
        return FileResponse(ROOT / "app/static/index.html")

    @app.get("/api/session")
    def session(request: Request, surface: str = "client"):
        user = actor(request, surface)
        with store.db() as db:
            settings = config(db)
            initialized = bool(db.execute("SELECT 1 FROM users").fetchone())
        return {"user": {key: value for key, value in user.items() if key != "token"}, "initialized": initialized, "demo": demo, "demo_enabled": demo or demo_enabled(store),
                "public_on": settings["public_on"], "private_on": settings["private_on"],
                "models": d.model_routes(settings), "stand_label": getattr(workflow, "stand_label", None)}

    def finish_login(request, surface, row, role, pending_chat, response):
        token, chat_id = uuid4().hex, None
        pending_profile = None
        with store.db(write=True) as db:
            if not db.execute("SELECT 1 FROM users WHERE id=? AND password=?", (row["id"], row["password"])).fetchone():
                raise HTTPException(401, "Учётные данные изменились. Войдите заново.")
            db.execute("DELETE FROM sessions WHERE token=? OR expires<=?", (request.cookies.get(names[surface]), int(time.time())))
            db.execute("INSERT INTO sessions VALUES(?,?,?)", (token, row["id"], int(time.time()) + MAX_AGE))
            if role == "student" and pending_chat:
                pending = db.execute("SELECT task FROM chats WHERE id=? AND guest=? AND state='login' AND owner IS NULL",
                                     (pending_chat, request.state.guest)).fetchone()
                if pending:
                    chat_id, task = uuid4().hex, json.loads(pending["task"])
                    task["id"] = uuid4().hex
                    profile = task.get("profile_lookup")
                    state = "new" if profile else "consent" if config(db)["private_on"] else "disabled"
                    db.execute("INSERT INTO chats(id,owner,state,task) VALUES(?,?,?,?)",
                               (chat_id, row["id"], state, None if profile else dumps(task)))
                    if profile:
                        settings = config(db)
                        pending_profile = (profile, settings, workflow.ollama_key(db, settings), d.profile_answer(db, row, profile))
                    else:
                        d.message(db, chat_id, "router", PRIVATE_TEXT[state])
        if pending_profile:
            workflow.profile_reply(chat_id, dict(row) | {"token": token}, *pending_profile)
        cookie(response, names[surface], token, request)
        if not demo:
            response.set_cookie(WORKSPACE_COOKIE, "private", httponly=True, samesite="strict", secure=request.url.scheme == "https")
        return {"chat": chat_id}

    @app.post("/api/login/{surface}")
    def login(request: Request, surface: str, body: Login, response: Response):
        role = {"client": "student", "adminvk": "admin", "dev": "dev"}.get(surface)
        if demo or not role:
            raise HTTPException(404, "Раздел входа не найден.")
        with store.db() as db:
            row = db.execute("SELECT * FROM users WHERE login=? AND role=?", (body.login.lower(), role)).fetchone()
        valid = password_ok(body.password, row["password"] if row else DUMMY_HASH)
        if not row or not valid:
            raise HTTPException(401, "Неверный логин или пароль для этого раздела.")
        return finish_login(request, surface, row, role, body.pending_chat, response)

    @app.get("/api/demo/profiles")
    def list_demo_profiles():
        if not demo:
            raise HTTPException(404, "Демо-вход выключен.")
        with store.db() as db:
            return [dict(row) for row in db.execute("SELECT login,name FROM users WHERE role='student' ORDER BY login DESC")]

    @app.post("/api/demo/login/{surface}")
    def demo_login(request: Request, surface: str, body: DemoLogin, response: Response):
        credentials = {"client": ("student", body.login), "adminvk": ("admin", "admin"), "dev": ("dev", "developer")}
        if not demo or surface not in credentials:
            raise HTTPException(404, "Демо-вход выключен.")
        role, login_name = credentials[surface]
        with store.db() as db:
            row = db.execute("SELECT * FROM users WHERE login=? AND role=?", (login_name, role)).fetchone()
        if not row:
            raise HTTPException(404, "Учебный профиль не найден.")
        return finish_login(request, surface, row, role, body.pending_chat, response)

    @app.get("/api/demo/settings")
    def read_demo_settings(request: Request):
        if demo or actor(request, "dev")["role"] != "dev":
            raise HTTPException(403, "Откройте рабочую консоль разработчика.")
        return {"enabled": demo_enabled(store)}

    @app.put("/api/demo/settings")
    def save_demo_settings(request: Request, body: DemoSetting, response: Response):
        user = actor(request, "dev")
        if demo or user["role"] != "dev":
            raise HTTPException(403, "Откройте рабочую консоль разработчика.")
        with store.db(write=True) as db:
            db.execute("INSERT INTO settings VALUES('passwordless_demo',?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (dumps(body.enabled),))
            db.execute("INSERT INTO audit(actor,surface,action) VALUES(?,'dev',?)",
                       (user["id"], "demo.enabled" if body.enabled else "demo.disabled"))
        response.set_cookie(WORKSPACE_COOKIE, "private", httponly=True, samesite="strict", secure=request.url.scheme == "https")
        return {"enabled": body.enabled}

    @app.post("/api/logout")
    def logout(request: Request, response: Response, surface: str = "client"):
        if surface not in names:
            raise HTTPException(404, "Раздел входа не найден.")
        name = names[surface]
        with store.db(write=True) as db:
            db.execute("DELETE FROM sessions WHERE token=?", (request.cookies.get(name),))
        response.delete_cookie(name)
        if surface == "client":
            cookie(response, guest_name, uuid4().hex, request)
        return {"ok": True}

    @app.get("/api/chats")
    def chats(request: Request):
        user = actor(request)
        with store.db() as db:
            rows = db.execute(
                "SELECT c.id,c.state,c.updated,(SELECT text FROM messages WHERE chat=c.id AND role='user' ORDER BY id LIMIT 1) AS title "
                "FROM chats c WHERE owner=? OR (owner IS NULL AND guest=?) ORDER BY updated DESC,rowid DESC",
                (user["id"] if user["role"] == "student" else None, user["token"] if user["role"] == "guest" else None))
            return [{"id": r["id"], "state": r["state"], "title": (r["title"] or "Новый диалог")[:80]} for r in rows]

    @app.post("/api/chats")
    def create_chat(request: Request):
        user = actor(request)
        if user["role"] not in {"guest", "student"}:
            raise HTTPException(403, "Для личного чата войдите в учебный профиль.")
        chat = uuid4().hex
        with store.db(write=True) as db:
            db.execute("INSERT INTO chats(id,owner,guest,state) VALUES(?,?,?,'new')", (chat, user.get("id"), user["token"] if user["role"] == "guest" else None))
        return {"id": chat}

    @app.get("/api/chats/{chat}")
    def get_chat(request: Request, chat: str):
        return workflow.view(chat, actor(request))

    @app.post("/api/chats/{chat}/messages")
    def send(request: Request, chat: str, body: Message):
        if not body.text.strip():
            raise HTTPException(422, "Введите вопрос.")
        return workflow.speak(chat, actor(request), body.text.strip(), body.preferences.model_dump() if body.preferences else None)

    @app.post("/api/chats/{chat}/control")
    def control(request: Request, chat: str, body: Control):
        return workflow.control(chat, actor(request), body.action, body.contract, body.offer)

    @app.delete("/api/chats/{chat}")
    def delete_chat(request: Request, chat: str):
        with store.db(write=True) as db:
            workflow.chat(db, chat, actor(request))
            db.execute("DELETE FROM chats WHERE id=?", (chat,))
            record(db, uuid4().hex, "deletion", state="deleted")
        return {"ok": True}

    @app.put("/api/chats/{chat}/drafts/{version}")
    def edit(request: Request, chat: str, version: int, body: DraftEdit):
        user = actor(request)
        if not body.text.strip():
            raise HTTPException(422, "Введите текст черновика.")
        workflow.update_draft(chat, user, version, body.text)
        return workflow.view(chat, user)

    @app.post("/api/chats/{chat}/drafts/{version}/confirm")
    def confirm(request: Request, chat: str, version: int):
        user = actor(request)
        workflow.update_draft(chat, user, version)
        return workflow.view(chat, user)

    @app.get("/api/program")
    def program():
        with store.db() as db:
            return [dict(row) for row in db.execute("SELECT code,title,version FROM docs WHERE kind='public' AND active=1 ORDER BY code")]

    @app.get("/api/documents/{code}/{version}")
    def document(request: Request, code: str, version: int):
        user = actor(request)
        with store.db() as db:
            row = db.execute("SELECT * FROM public_documents WHERE code=? AND version=? AND active=1",
                             (code, version)).fetchone()
            if not row and user["role"] == "student":
                row = db.execute("SELECT * FROM private_documents WHERE code=? AND version=? AND owner=?",
                                 (code, version, user["id"])).fetchone()
            if not row:
                raise HTTPException(404, "Документ не найден или недоступен.")
            doc = d.row_doc(row)
            return {key: doc[key] for key in ("code", "title", "version", "kind", "active", "clauses")}

    app.include_router(ops_routes(store, providers, cipher, actor, workflow))
    app.mount("/static", StaticFiles(directory=ROOT / "app/static"), name="static")
    if not demo:
        def demo_factory():
            location = store.path.with_name(store.path.stem + "-demo.sqlite")
            isolated = create_app(location, providers, cipher, demo=True)
            demo_store = isolated.state.store
            with demo_store.db() as db:
                exists = db.execute("SELECT 1 FROM users").fetchone()
            if not exists:
                passwords = {login: secrets.token_urlsafe(22) for login, *_ in ACCOUNTS}
                initialize(demo_store, passwords)
            return isolated

        app.add_middleware(DemoDispatch, store=store, demo_factory=demo_factory)
    return app
