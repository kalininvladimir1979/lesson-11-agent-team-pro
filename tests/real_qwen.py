"""Run the two real, synthetic Qwen requests through the same API as the chat."""
import argparse
import json
import platform
import secrets
import subprocess
import tempfile
from pathlib import Path

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.main import create_app
from app.providers import Providers
from app.setup import ACCOUNTS, initialize


class Capture(Providers):
    def __init__(self):
        super().__init__()
        self.runs = []

    def qwen(self, cfg, key, instruction, scope, excerpts, followup=False):
        event = {"scope": scope, "followup": followup, "excerpts": excerpts}
        self.runs.append(event)
        try:
            answer, metrics = super().qwen(cfg, key, instruction, scope, excerpts, followup)
            event.update(answer=answer, metrics=metrics)
            return answer, metrics
        except Exception as exc:
            event["error"] = str(exc)
            raise


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", default="evidence/qwen-real.json", type=Path)
    args = parser.parse_args()
    model = Capture()
    headers = {"X-Lesson-Client": "1"}
    with tempfile.TemporaryDirectory() as root:
        app = create_app(root + "/qwen.sqlite", model, Fernet(Fernet.generate_key()))
        ps = {account[0]: secrets.token_urlsafe(16) for account in ACCOUNTS}
        initialize(app.state.store, ps)
        admin = TestClient(app, headers=headers)
        student = TestClient(app, headers=headers)
        assert admin.post("/api/login/adminvk", json={"login": "admin", "password": ps["admin"]}).is_success
        assert student.post("/api/login/client", json={"login": "marina", "password": ps["marina"]}).is_success
        connection = admin.post("/api/ops/adminvk/connections/ollama").json()
        chat = "/api/chats/" + student.post("/api/chats").json()["id"]
        query = "Проверь, есть ли у меня индивидуальные консультации по договору и дополнению. Если есть, помоги составить запрос на консультацию."
        offer = student.post(chat + "/messages", json={"text": query}).json()
        assert offer["state"] == "consent"
        first = student.post(chat + "/control", json={"action": "grant", "offer": offer["task"]["offer"]}).json()
        second = student.post(chat + "/messages", json={"text": "А по дополнению?"}).json()
        b = subprocess.run(["ollama", "show", "qwen2.5:3b"], capture_output=True, text=True, check=True)
        cpu = next((line.split(":", 1)[1].strip() for line in Path("/proc/cpuinfo").read_text().splitlines()
                    if line.startswith("model name")), platform.processor())
        out = {"request": query, "followup": "А по дополнению?", "connection": connection,
               "model": b.stdout, "host": {"cpu": cpu, "os": platform.system(),
               "ram": Path("/proc/meminfo").read_text().splitlines()[0]},
               "runs": model.runs, "states": [first["state"], second["state"]],
               "verification": [first["task"]["result"], second["task"]["result"]],
               "transcript": second["messages"], "trace": admin.get("/api/ops/adminvk/report").json()["events"]}
        args.output.write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n")
        print(out["states"])
        if out["states"] != ["draft", "draft"]:
            raise SystemExit("Сверка реального вывода не пройдена. Ответы записаны в отчёт.")


if __name__ == "__main__":
    main()
