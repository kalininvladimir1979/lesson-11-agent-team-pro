"""Capture the two OpenAI chat cases and the six real A/B calls from the lesson."""
import argparse
from datetime import UTC, datetime
import json
import os
from pathlib import Path
import secrets
import sqlite3
from tempfile import TemporaryDirectory

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.main import create_app
from app.ops import vault_reader
from app.providers import OPENAI, ProviderError, Providers
from app.setup import ACCOUNTS, initialize
from app.store import ROOT, config, dumps, local_key

HEADERS = {"X-Lesson-Client": "1"}
PUBLIC = "Что входит в программу?"
MIXED = "Что входит в программу? Проверь по моему договору CTR-101: доступны ли мне индивидуальные консультации?"


def save(directory, name, value):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")


def project_credentials(area, requested_model):
    key = os.getenv("LESSON_OPENAI_KEY")
    if key:
        return key, requested_model or "gpt-4.1-mini"
    path = Path(os.getenv("LESSON_DB", ROOT / ".local/lesson.sqlite")).resolve()
    if area == "demo":
        path = path.with_name(path.stem + "-demo.sqlite")
    if not path.is_file():
        return None, requested_model or "gpt-4.1-mini"
    cipher = local_key()
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        return vault_reader(cipher)(db, "openai"), requested_model or config(db)["gpt"]


def check_access(provider, key, model):
    url = OPENAI + "/models" + ("/" + model if key else "")
    try:
        value, metrics = provider.call("GET", url, 12, key)
    except ProviderError as exc:
        return {"state": "blocked", "reason": exc.args[0], "model": model, **exc.metrics}
    return {"state": "ready", "model": value.get("id", model), **metrics}


class Capture(Providers):
    def __init__(self, transport=None):
        super().__init__(transport)
        self.bodies = []

    def call(self, method, url, timeout, key=None, payload=None, retries=0):
        if method == "POST" and url == OPENAI + "/chat/completions":
            self.bodies.append(payload)
        return super().call(method, url, timeout, key, payload, retries)


def run_cases(directory, provider, key, model):
    with TemporaryDirectory(prefix="lesson-11-openai-") as root:
        cipher = Fernet(Fernet.generate_key())
        app = create_app(Path(root) / "openai.sqlite", provider, cipher)
        passwords = {login: secrets.token_urlsafe(18) for login, *_ in ACCOUNTS}
        initialize(app.state.store, passwords)
        with app.state.store.db(write=True) as db:
            db.execute("INSERT INTO secrets VALUES(?,?)", ("openai", cipher.encrypt(key.encode()).decode()))
            db.execute("INSERT INTO settings VALUES(?,?),(?,?)", ("public_fallback", dumps(False), "gpt", dumps(model)))
        student = TestClient(app, headers=HEADERS)
        dev = TestClient(app, headers=HEADERS)
        student.post("/api/login/client", json={"login": "marina", "password": passwords["marina"]}).raise_for_status()
        dev.post("/api/login/dev", json={"login": "developer", "password": passwords["developer"]}).raise_for_status()
        cases = []
        for question in (PUBLIC, MIXED):
            chat = "/api/chats/" + student.post("/api/chats").raise_for_status().json()["id"]
            before = len(provider.bodies)
            response = student.post(chat + "/messages", json={"text": question}).raise_for_status().json()
            answer = next(msg for msg in reversed(response["messages"]) if msg["role"] == "public")
            outgoing = provider.bodies[before:]
            if len(outgoing) != 1 or not answer["meta"].get("model"):
                save(directory, "openai-live-failed-case.json", {"state": response["state"], "answer": answer})
                raise RuntimeError("Публичный ответ не прошёл проверку; сохранён отчёт о попытке.")
            raw = dumps(outgoing[0])
            if any(text in raw for text in ("CTR-101", "Марина", "по моему договору", chat.rsplit("/", 1)[-1])):
                raise RuntimeError("Проверка изоляции внешнего запроса не прошла.")
            if question == MIXED and response["state"] != "consent":
                raise RuntimeError("Смешанный вопрос не сохранил отдельный этап согласия.")
            cases.append({"question": question, "state": response["state"], "private_calls": response["task"].get("calls", 0),
                          "answer": answer, "request_body": outgoing[0]})
        compared = dev.post("/api/ops/dev/compare").raise_for_status().json()
        save(directory, "gpt-context-ab-real.json", compared)
        save(directory, "gpt-public-cases-real.json", cases)
        report = dev.get("/api/ops/dev/report").raise_for_status().json()
        save(directory, "gpt-trace-real.json", report)
    rows = compared["rows"]
    if [row["variant"] for row in rows] != ["A", "B", "A", "B", "A", "B"]:
        raise RuntimeError("Нарушено чередование A/B.")
    if not all(row["reason"] == "ok" for row in rows):
        raise RuntimeError("Не все вызовы A/B завершились ответом. Подробности в выгрузке.")
    return {"public_cases": len(cases), "comparison_cases": len(rows),
            "verified_cases": sum(row["groups"] and row["contract"] and row["references"] for row in rows)}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--key-from", choices=("working", "demo"), default="demo")
    parser.add_argument("--model")
    parser.add_argument("--output", type=Path, default=Path("evidence"))
    args = parser.parse_args()
    key, model = project_credentials(args.key_from, args.model)
    provider = Capture()
    access = check_access(provider, key, model)
    access["checked_at"] = datetime.now(UTC).isoformat()
    save(args.output, "openai-access.json", access)
    if access["state"] != "ready" or not key:
        parser.exit(2, "OpenAI: " + (access["reason"] if key or access.get("reason") == "region_unsupported" else "нужен ключ") + "\n")
    result = run_cases(args.output, provider, key, model)
    print("Живые проверки OpenAI:", dumps(result))


if __name__ == "__main__":
    main()
