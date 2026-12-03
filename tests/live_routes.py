"""Test live Ollama chat on a temporary copy of the synthetic exercise."""
import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.main import create_app
from app.setup import ACCOUNTS, initialize


def main():
    with TemporaryDirectory() as root:
        app = create_app(root + "/live.sqlite", cipher=Fernet(Fernet.generate_key()))
        passwords = {login: secrets.token_urlsafe(16) for login, *_ in ACCOUNTS}
        initialize(app.state.store, passwords)
        browser = TestClient(app, headers={"X-Lesson-Client": "1"})
        browser.post("/api/login/client", json={"login": "marina", "password": passwords["marina"]}).raise_for_status()
        chat = "/api/chats/" + browser.post("/api/chats").raise_for_status().json()["id"]
        data = []
        for query in ("Что входит в программу?", "Что за договор есть со мной?", "Какая у меня программа по договру?"):
            response = browser.post(chat + "/messages", json={"text": query}).raise_for_status().json()["messages"][-1]
            data.append({"question": query, "answer": response["text"], **response["meta"]})
        output = Path("evidence/live-chat-routes.json")
        output.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
        for result, expected in zip(data, ("группов", "CTR-101", "Практика ИИ"), strict=True):
            assert result.get("model") == "qwen2.5:3b" and expected.lower() in result["answer"].lower(), result
        assert data[0].get("fallback_reason") == "missing_key"
        identification = browser.post(chat + "/messages", json={"text": "Что за договор есть со мной?"}).raise_for_status().json()
        assert identification["messages"][-1]["meta"]["links"][0]["source_id"] == "CTR-101"
        overview = browser.post(chat + "/messages", json={"text": "Что в нём?"}).raise_for_status().json()
        assert overview["state"] == "consent"
        analysis = browser.post(chat + "/control", json={"action": "grant", "offer": overview["task"]["offer"]}).raise_for_status().json()
        assert analysis["state"] == "overview", analysis
        assert any(ref["source_id"] == "ADD-101" and ref["clause_id"] == "2" for ref in analysis["task"]["result"]["grounds"])
        assert analysis["messages"][-1]["meta"]["model"] == "qwen2.5:3b"
        assert not analysis["drafts"]
        Path("evidence/live-contract-overview.json").write_text(json.dumps(analysis["messages"][-1], ensure_ascii=False, indent=2) + "\n")
        print("Реальные ответы Ollama по публичной карточке, профилю и условиям договора.")


if __name__ == "__main__":
    main()
