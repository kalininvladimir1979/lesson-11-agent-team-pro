import json
import re
from datetime import date
from statistics import median
from typing import Literal
from uuid import uuid4

from cryptography.fernet import InvalidToken
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field, model_validator

from . import domain as d
from .providers import LOCAL, OPENAI, ProviderError, local_urls
from .store import DEFAULTS, config, dumps, insert_document, password_hash, prompt, record

BOOLEANS = {"public_on", "private_on", "public_fallback", "show_routes", "demo_date"}
WORK = BOOLEANS
RANGES = {"gpt_timeout": (2, 120), "qwen_timeout": (2, 180), "retries": (0, 2),
          "output_tokens": (200, 2000), "context_chars": (1200, 30000)}


class Document(BaseModel):
    code: str = Field(pattern=r"^[A-Z0-9][A-Z0-9-]{1,44}$")
    kind: Literal["public", "contract", "addendum"]
    title: str = Field(min_length=3, max_length=200)
    owner: int | None = None
    program: str = Field(min_length=1, max_length=80)
    related: str | None = None
    replaces: str | None = None
    signed: bool = False
    starts: date | None = None
    ends: date | None = None
    active: bool = False
    clauses: dict[str, str] = Field(min_length=1, max_length=30)
    count: int = Field(default=0, ge=0, le=100)
    duration_minutes: int = Field(default=0, ge=0, le=480)

    @model_validator(mode="after")
    def consistency(self):
        if any(not re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", k) or not v.strip() or len(v) > 2000
               for k, v in self.clauses.items()):
            raise ValueError("Нужны нумерованные непустые пункты до 2000 символов каждый.")
        if self.kind != "public" and self.owner is None:
            raise ValueError("Укажите владельца закрытого документа.")
        if self.kind == "public" and any((self.owner, self.related, self.starts, self.ends)):
            raise ValueError("Публичная карточка не привязывается к профилю или договору.")
        if self.kind == "addendum" and not (self.related and self.replaces and self.starts and self.ends and self.starts <= self.ends):
            raise ValueError("Для дополнения укажите договор, заменяемый пункт и даты.")
        return self


class Profile(BaseModel):
    login: str = Field(pattern=r"^[a-z][a-z0-9_-]{2,35}$")
    name: str = Field(min_length=3, max_length=150)
    password: str | None = Field(default=None, min_length=10, max_length=160)
    training: bool = True


class Secret(BaseModel):
    value: str = Field(min_length=6, max_length=500, pattern=r"^[!-~]+$")


class PromptChange(BaseModel):
    body: str | None = Field(default=None, min_length=10, max_length=4000)
    version: int | None = Field(default=None, ge=1)


def vault_reader(cipher):
    def read(db, name):
        row = db.execute("SELECT value FROM secrets WHERE key=?", (name,)).fetchone()
        if not row or not cipher:
            return None
        try:
            return cipher.decrypt(row["value"].encode()).decode()
        except InvalidToken:
            return None
    return read


def validate_settings(patch, allowed):
    for key, value in patch.items():
        ok = key in allowed
        if key in BOOLEANS:
            ok &= type(value) is bool
        elif key in RANGES:
            lo, hi = RANGES[key]
            ok &= type(value) is int and lo <= value <= hi
        elif key == "temperature":
            ok &= type(value) in {int, float} and 0 <= value <= 1
        elif key == "ollama":
            ok &= isinstance(value, str) and value in local_urls()
        else:
            ok &= isinstance(value, str) and bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,99}", value))
        if not ok:
            raise HTTPException(422, f"Недопустимое значение или поле: {key}")


def report(db):
    return [{"run_id": r["run"], "stage": r["stage"], "at": r["created"], **json.loads(r["details"])}
            for r in db.execute("SELECT * FROM events ORDER BY id DESC LIMIT 300")]


def ops_routes(store, providers, cipher, actor, workflow):
    router = APIRouter(prefix="/api/ops")
    read = vault_reader(cipher)

    def operator(request, surface, admin=False, dev=False):
        user = actor(request, surface)
        role = {"adminvk": "admin", "dev": "dev"}.get(surface)
        if role is None or user.get("role") != role or (admin and role != "admin") or (dev and role != "dev"):
            raise HTTPException(403, "Используйте вход для этой роли.")
        return user

    def audit(db, user, surface, action):
        db.execute("INSERT INTO audit(actor,surface,action) VALUES(?,?,?)", (user["id"], surface, action))

    @router.get("/{surface}")
    def dashboard(request: Request, surface: str):
        user = operator(request, surface)
        with store.db() as db:
            settings = config(db)
            installed = {}
            for name in ("openai", "ollama"):
                saved = bool(db.execute("SELECT 1 FROM secrets WHERE key=?", (name,)).fetchone())
                installed[name] = {"saved": saved, "mask": "••••••••" if saved else None, "usable": bool(read(db, name))}
            audit_rows = [dict(r) for r in db.execute(
                "SELECT users.login, surface, action, created FROM audit JOIN users ON users.id=audit.actor ORDER BY audit.id DESC LIMIT 40")]
            return {"user": user["name"], "settings": settings, "secrets": installed, "cipher_ready": bool(cipher),
                    "proxy": next(iter(local_urls() - {LOCAL}), None), "events": report(db), "audit": audit_rows,
                    "prompts": [dict(r) for r in db.execute("SELECT * FROM prompts ORDER BY role, version DESC")] if surface == "dev" else []}

    @router.put("/{surface}/settings")
    def change_settings(request: Request, surface: str, patch: dict):
        user = operator(request, surface)
        validate_settings(patch, set(DEFAULTS) if surface == "dev" else WORK)
        with store.db(write=True) as db:
            for key, value in patch.items():
                db.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, dumps(value)))
            if patch:
                audit(db, user, surface, "settings:" + ",".join(sorted(patch)))
        return {"ok": True}

    @router.put("/{surface}/secrets/{name}")
    def update_secret(request: Request, surface: str, name: str, body: Secret):
        user = operator(request, surface)
        if name not in {"openai", "ollama"} or (name == "ollama" and len(local_urls()) < 2):
            raise HTTPException(404, "Интеграция не подключена.")
        if not cipher:
            raise HTTPException(503, "Установите LESSON_MASTER_KEY в окружении сервера.")
        with store.db(write=True) as db:
            encrypted = cipher.encrypt(body.value.encode()).decode()
            db.execute("INSERT INTO secrets VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (name, encrypted))
            audit(db, user, surface, "secret.saved:" + name)
        return {"saved": True, "mask": "••••••••"}

    @router.delete("/{surface}/secrets/{name}")
    def delete_secret(request: Request, surface: str, name: str):
        user = operator(request, surface)
        if name not in {"openai", "ollama"}:
            raise HTTPException(404, "Интеграция не найдена.")
        with store.db(write=True) as db:
            db.execute("DELETE FROM secrets WHERE key=?", (name,))
            audit(db, user, surface, "secret.deleted:" + name)
        return {"saved": False}

    @router.post("/{surface}/connections/{name}")
    def connection(request: Request, surface: str, name: str):
        user = operator(request, surface)
        with store.db() as db:
            cfg, key = config(db), read(db, name)
        run, metrics = uuid4().hex, {"calls": 0}
        details = {}
        try:
            if name == "openai":
                if not key:
                    raise ProviderError("missing_key")
                path = OPENAI + "/models/" + cfg["gpt"]
                value, metrics = providers.call("GET", path, cfg["gpt_timeout"], key)
                details = {"model": value.get("id", cfg["gpt"])}
            elif name == "ollama":
                if cfg["ollama"] not in local_urls():
                    raise ProviderError("invalid_ollama_address")
                if cfg["ollama"] == LOCAL:
                    key = None
                version, first = providers.call("GET", cfg["ollama"] + "/api/version", cfg["qwen_timeout"], key)
                metrics = first
                tags, second = providers.call("GET", cfg["ollama"] + "/api/tags", cfg["qwen_timeout"], key)
                metrics = {k: first[k] + second[k] for k in first}
                details = {"version": version.get("version"), "model": cfg["qwen"],
                           "tag_installed": any(model.get("name") == cfg["qwen"] for model in tags.get("models", []))}
            else:
                raise HTTPException(404, "Интеграция не найдена.")
            reason = "model_missing" if details.get("tag_installed") is False else "ok"
        except ProviderError as exc:
            metrics = exc.metrics | {"calls": metrics.get("calls", 0) + exc.metrics.get("calls", 0),
                                     "ms": metrics.get("ms", 0) + exc.metrics.get("ms", 0)}
            reason = exc.args[0]
        with store.db(write=True) as db:
            record(db, run, "connection", provider=name, reason=reason, **metrics, **details)
            audit(db, user, surface, "connection.test:" + name)
        return {"reason": reason, **metrics, **details}

    @router.get("/{surface}/library")
    def library(request: Request, surface: str):
        operator(request, surface, admin=True)
        with store.db() as db:
            return {"profiles": [dict(r) for r in db.execute("SELECT id,login,name,training FROM users WHERE role='student' ORDER BY login")],
                    "docs": [d.row_doc(r) for r in db.execute("SELECT * FROM public_documents UNION ALL SELECT * FROM private_documents ORDER BY code,version DESC")]}

    @router.put("/{surface}/profiles")
    def save_profile(request: Request, surface: str, body: Profile):
        user = operator(request, surface, admin=True)
        with store.db(write=True) as db:
            row = db.execute("SELECT * FROM users WHERE login=?", (body.login,)).fetchone()
            if row:
                if row["role"] != "student":
                    raise HTTPException(409, "Логин занят.")
                new_hash = password_hash(body.password) if body.password else row["password"]
                db.execute("UPDATE users SET name=?,training=?,password=? WHERE id=?",
                           (body.name, body.training, new_hash, row["id"]))
                if body.password:
                    db.execute("DELETE FROM sessions WHERE user_id=?", (row["id"],))
            elif body.password:
                db.execute("INSERT INTO users(login,name,password,role,training) VALUES(?,?,?,'student',?)",
                           (body.login, body.name, password_hash(body.password), body.training))
            else:
                raise HTTPException(422, "Для нового профиля задайте пароль.")
            audit(db, user, surface, "profile.saved")
        return {"ok": True}

    @router.post("/{surface}/documents")
    def add_doc(request: Request, surface: str, body: Document):
        user = operator(request, surface, admin=True)
        data = body.model_dump(mode="json")
        with store.db(write=True) as db:
            earlier = db.execute("SELECT * FROM docs WHERE code=? ORDER BY version DESC LIMIT 1", (body.code,)).fetchone()
            if earlier and (earlier["kind"] != body.kind or earlier["owner"] != body.owner):
                raise HTTPException(409, "Для изменения типа или владельца используйте новый идентификатор.")
            if body.owner and not db.execute("SELECT 1 FROM users WHERE id=? AND role='student'", (body.owner,)).fetchone():
                raise HTTPException(422, "Учебный профиль не найден.")
            if body.kind == "addendum" and not db.execute(
                    "SELECT 1 FROM docs WHERE code=? AND kind='contract' AND owner=? AND program=?",
                    (body.related, body.owner, body.program)).fetchone():
                raise HTTPException(422, "Укажите договор этого учащегося из той же программы.")
            if body.active:
                db.execute("UPDATE docs SET active=0 WHERE code=?", (body.code,))
            version = earlier["version"] + 1 if earlier else 1
            insert_document(db, code=body.code, version=version, kind=body.kind, title=body.title, owner=body.owner,
                            program=body.program, related=body.related, replaces=body.replaces, signed=body.signed,
                            starts=data["starts"], ends=data["ends"], active=body.active, clauses=body.clauses,
                            facts={"count": body.count, "duration_minutes": body.duration_minutes})
            audit(db, user, surface, "document.version_created")
        return {"version": version}

    @router.put("/{surface}/documents/{code}/{version}")
    def activate_doc(request: Request, surface: str, code: str, version: int, active: bool):
        user = operator(request, surface, admin=True)
        with store.db(write=True) as db:
            if not db.execute("SELECT 1 FROM docs WHERE code=? AND version=?", (code, version)).fetchone():
                raise HTTPException(404, "Версия не найдена.")
            if active:
                db.execute("UPDATE docs SET active=0 WHERE code=?", (code,))
            db.execute("UPDATE docs SET active=? WHERE code=? AND version=?", (active, code, version))
            audit(db, user, surface, "document.activation_changed")
        return {"active": active}

    @router.post("/{surface}/prompts/{role}")
    def change_prompt(request: Request, surface: str, role: str, body: PromptChange):
        user = operator(request, surface, dev=True)
        with store.db(write=True) as db:
            latest = db.execute("SELECT max(version) FROM prompts WHERE role=?", (role,)).fetchone()[0]
            if latest is None:
                raise HTTPException(404, "Роль не найдена.")
            if (body.body is None) == (body.version is None):
                raise HTTPException(422, "Укажите новую инструкцию или существующую версию.")
            version = body.version if body.version is not None else latest + 1
            if body.body is not None:
                db.execute("INSERT INTO prompts VALUES(?,?,?,0)", (role, version, body.body))
            if not db.execute("SELECT 1 FROM prompts WHERE role=? AND version=?", (role, version)).fetchone():
                raise HTTPException(404, "Версия инструкции не найдена.")
            db.execute("UPDATE prompts SET active=(version=?) WHERE role=?", (version, role))
            audit(db, user, surface, "prompt.activated:" + role)
        return {"version": version}

    @router.post("/{surface}/compare")
    def compare(request: Request, surface: str):
        operator(request, surface, dev=True)
        run = uuid4().hex
        with store.db() as db:
            cfg, key, instruction = config(db), read(db, "openai"), prompt(db, "public")
            if not key:
                raise HTTPException(409, "Сохраните действующий ключ OpenAI в разделе «Ключи платформы».")
            question, full = d.public_context(db, "combined", full=True)
            _, narrow = d.public_context(db, "combined")
        rows = []
        for index in range(6):
            variant = "A" if index % 2 == 0 else "B"
            refs = full if variant == "A" else narrow
            row = {"variant": variant, "index": index + 1, "context_chars": len(dumps(refs)), "calls": 0,
                   "model": cfg["gpt"], "source_versions": sorted({ref["version"] for ref in refs}),
                   "temperature": cfg["temperature"], "max_output": cfg["output_tokens"]}
            try:
                answer, links, stats = workflow.public(cfg, instruction, key, question, refs)
                row.update(stats)
                row.update(reason="ok", groups=bool(re.search(r"группов\w+\s+занят", answer, re.I)),
                           contract=bool(re.search(r"договор", answer, re.I) and re.search(r"индивидуальн", answer, re.I)),
                           references={"2.1", "3.2"} <= {ref["clause_id"] for ref in links},
                           answer=answer, cited_clauses=[{key: ref[key] for key in ("source_id", "version", "clause_id")}
                                                          for ref in links])
            except ProviderError as exc:
                row.update(exc.metrics)
                row["reason"] = exc.args[0]
            rows.append(row)
            with store.db(write=True) as db:
                record(db, run, "comparison", role="Общий консультант", route="OpenAI API",
                       **{key: value for key, value in row.items() if key != "answer"})
        summaries = {}
        for variant in ("A", "B"):
            group = [row for row in rows if row["variant"] == variant and row["reason"] == "ok"]
            summaries[variant] = {
                metric: median([row[metric] for row in group if row.get(metric) is not None])
                if any(row.get(metric) is not None for row in group) else None
                for metric in ("ms", "context_chars", "input_tokens", "output_tokens")
            }
        return {"run_id": run, "question": question, "rows": rows, "medians": summaries}

    @router.get("/{surface}/report")
    def export(request: Request, surface: str):
        operator(request, surface)
        with store.db() as db:
            return {"events": report(db)}

    return router
