import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import httpx
import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app.main import create_app
from app.providers import Providers
from app.setup import ACCOUNTS, initialize

QUERY = ("Проверь, есть ли у меня индивидуальные консультации по договору и дополнению. "
         "Если есть, помоги составить запрос на консультацию.")
MIXED = "Что входит в программу? Проверь мой договор CTR-101. Есть ли у меня индивидуальные консультации?"
HEADERS = {"X-Lesson-Client": "1"}


class Scenario:
    def __init__(self, root):
        self.file = root / "acceptance.sqlite"
        self.cipher = Fernet(Fernet.generate_key())
        self.passwords = {login: secrets.token_urlsafe(18) for login, *_ in ACCOUNTS}
        self.client = {}
        self.public_requests = []
        self.qwen_requests = []
        self.openai_result = {"answer": "В программу входят групповые занятия. Индивидуальные консультации назначаются по условиям договора.",
                              "references": ["PUB-01@1#2.1", "PUB-01@1#3.2"]}
        self.qwen_result = simulated_local_answer
        self.app = self.app_on_disk()
        initialize(self.app.state.store, self.passwords)
        for login, role in (("admin", "adminvk"), ("developer", "dev"), ("marina", "client"), ("ilya", "client")):
            self.client[login] = self.authenticate(self.app, login, role)
        self.client["guest"] = TestClient(self.app, headers=HEADERS)

    def app_on_disk(self):
        return create_app(self.file, Providers(httpx.MockTransport(self.transport)), self.cipher)

    def authenticate(self, app, login, surface):
        c = TestClient(app, headers=HEADERS)
        response = c.post(f"/api/login/{surface}", json={"login": login, "password": self.passwords[login]})
        assert response.status_code == 200, response.text
        return c

    def transport(self, request):
        if request.url.host == "api.openai.com":
            if request.method == "GET":
                return httpx.Response(200, json={"id": "gpt-4.1-mini"})
            payload = json.loads(request.content)
            self.public_requests.append(payload)
            input_data = json.loads(payload["messages"][1]["content"])
            keys = [f"{ref['source_id']}@{ref['version']}#{ref['clause_id']}" for ref in input_data["published_clauses"]]
            result = {"answer": self.openai_result["answer"], "references": keys if len(keys) <= 2 else self.openai_result["references"]}
            return httpx.Response(200, json={"model": payload["model"], "choices": [{"message": {"content": json.dumps(result)}}],
                                              "usage": {"prompt_tokens": 30 + len(keys) * 10, "completion_tokens": 9}})
        if request.url.path == "/api/chat":
            payload = json.loads(request.content)
            self.qwen_requests.append(payload)
            if self.qwen_result:
                return httpx.Response(200, json={"model": "qwen2.5:3b", "message": {"content": json.dumps(self.qwen_result(payload))}})
        raise httpx.ConnectError("Synthetic connection failure", request=request)

    @property
    def admin(self):
        return self.client["admin"]

    @property
    def dev(self):
        return self.client["developer"]

    def change(self, **settings):
        res = self.admin.put("/api/ops/adminvk/settings", json=settings)
        assert res.status_code == 200, res.text

    def key(self):
        value = "sk-TEST-" + secrets.token_urlsafe(20)
        assert self.admin.put("/api/ops/adminvk/secrets/openai", json={"value": value}).is_success
        return value

    def new(self, who="marina"):
        c = self.client[who]
        return c, "/api/chats/" + c.post("/api/chats").json()["id"]

    def send(self, c, chat, text=QUERY, **extra):
        res = c.post(chat + "/messages", json={"text": text, **extra})
        assert res.is_success, res.text
        return res.json()

    def control(self, c, chat, action):
        offer = c.get(chat).json()["task"].get("offer")
        res = c.post(chat + "/control", json={"action": action, "offer": offer})
        assert res.is_success, res.text
        return res.json()


@pytest.fixture
def app(tmp_path):
    return Scenario(tmp_path)


def test_public_payload_only_published_course(app):
    app.key()
    c, chat = app.new("guest")
    view = app.send(c, chat, "Что входит в программу?")
    assert view["messages"][-1]["meta"]["links"][0]["clause_id"] == "2.1"
    assert len(app.public_requests) == 1 and not app.qwen_requests
    outbound = json.loads(app.public_requests[-1]["messages"][1]["content"])
    assert outbound["question"] == "Что входит в программу?"
    assert [r["source_id"] for r in outbound["published_clauses"]] == ["PUB-01"]


def test_consent_and_refusal(app):
    c, chat = app.new()
    view = app.send(c, chat)
    assert view["state"] == "consent" and view["task"]["calls"] == 0
    assert [r["code"] for r in view["task"]["sources"]] == ["CTR-101", "ADD-101"]
    refused = app.control(c, chat, "decline")
    assert refused["state"] == "declined" and refused["task"]["calls"] == 0 and not refused["task"]["has_consent"]
    again = app.control(c, chat, "request")
    assert again["state"] == "consent"
    done = app.control(c, chat, "grant")
    assert done["state"] == "draft" and done["task"]["calls"] == 1 and done["drafts"]
    assert any(m["meta"].get("model") == "qwen2.5:3b" for m in done["messages"])
    assert not app.public_requests and len(app.qwen_requests) == 1


def test_mixed_payload_privacy_and_indivisible_clarification(app):
    app.key()
    c, chat = app.new("guest")
    view = app.send(c, chat, MIXED)
    assert view["state"] == "login"
    raw = json.dumps(app.public_requests[-1], ensure_ascii=False)
    for hidden in ["CTR-101", "Проверь мой договор", "Марина", chat.split("/")[-1]]:
        assert hidden not in raw
    assert len(app.public_requests) == 1 and not app.qwen_requests
    another, personal = app.new("marina")
    view = app.send(another, personal, "Расскажи, что входит в программу по моему договору и дополнению CTR-101")
    assert view["state"] == "clarify"
    assert len(app.public_requests) == 1


def test_guest_pending_intent_transfers_without_transcript(app):
    c, chat = app.new("guest")
    app.send(c, chat)
    res = c.post("/api/login/client", json={"login": "marina", "password": app.passwords["marina"], "pending_chat": chat.split("/")[-1]})
    view = c.get("/api/chats/" + res.json()["chat"]).json()
    assert view["state"] == "consent" and view["task"]["want_draft"]
    assert QUERY not in json.dumps(view, ensure_ascii=False)


def test_pro_positive_edit_confirm_and_repeat(app):
    c, chat = app.new()
    view = app.send(c, chat, preferences={"topic": "RAG", "time": "в пятницу", "signature": True})
    assert view["state"] == "consent"
    view = app.control(c, chat, "grant")
    assert view["state"] == "draft" and view["task"]["date"] == "2026-12-15"
    result = view["task"]["result"]
    assert [result["count"], result["duration_minutes"], result["valid_through"]] == [2, 45, "2027-01-31"]
    assert [r["clause_id"] for r in result["grounds"]] == ["4.1", "2", "3"]
    assert "RAG" in view["drafts"][0]["body"] and "в пятницу" in view["drafts"][0]["body"]
    body = view["drafts"][0]["body"] + "\nУчебная правка."
    edit = c.put(chat + "/drafts/1", json={"text": body}).json()
    assert [(r["version"], r["confirmed"]) for r in edit["drafts"]] == [(2, None), (1, None)]
    for _ in range(2):
        finish = c.post(chat + "/drafts/2/confirm").json()
        assert finish["state"] == "confirmed" and finish["drafts"][0]["body"] == body
    assert sum("Версия 2." in item["text"] for item in finish["messages"]) == 1
    assert len(app.qwen_requests) == 1 and not app.public_requests


@pytest.mark.parametrize(("user", "expected"), [("ilya", "ineligible"), ("marina", "insufficient_data")])
def test_contract_other_outcomes(app, user, expected):
    if expected == "insufficient_data":
        version = next(row for row in app.admin.get("/api/ops/adminvk/library").json()["docs"] if row["code"] == "ADD-101")
        record = version | version["facts"] | {"clauses": {"1": "Учебное дополнение без условий."}}
        assert app.admin.post("/api/ops/adminvk/documents", json=record).is_success
    c, chat = app.new(user)
    app.send(c, chat)
    completed = app.control(c, chat, "grant")
    assert completed["state"] == expected
    assert not completed["drafts"]
    again = app.send(c, chat, "Тогда составь запрос")
    assert not again["drafts"] and again["state"] == expected


def test_pro_context_restart_and_current_versions(app):
    c, chat = app.new()
    app.send(c, chat, "Проверь мой договор на индивидуальные консультации.")
    result = app.control(c, chat, "grant")
    assert result["state"] == "eligible" and not result["drafts"]
    c = app.authenticate(app.app_on_disk(), "marina", "client")
    result = app.send(c, chat, "А мне доступны консультации?")
    assert result["state"] == "eligible" and not app.public_requests
    result = app.send(c, chat, "А по дополнению?")
    assert result["state"] == "eligible"
    before = result["task"]["calls"]
    result = app.send(c, chat, "Тогда составь запрос")
    assert result["state"] == "draft" and result["task"]["calls"] == before
    expected_offer = result["task"]["offer"]
    assert expected_offer is None
    assert app.admin.put("/api/ops/adminvk/documents/ADD-101/1?active=false").is_success
    assert c.post(chat + "/drafts/1/confirm").status_code == 409
    assert c.get(chat).json()["drafts"][0]["stale"] == 1
    consent = app.send(c, chat, "А по дополнению?")
    assert consent["state"] == "consent" and not consent["task"]["has_consent"]


def test_real_unavailable_is_not_replaced(app):
    app.qwen_result = None
    c, chat = app.new()
    app.send(c, chat)
    view = app.control(c, chat, "grant")
    assert view["state"] == "error" and view["task"]["can_retry"] and not view["drafts"]
    assert len(app.qwen_requests) == 1 and not app.public_requests
    app.control(c, chat, "retry")
    assert len(app.qwen_requests) == 2


def simulated_local_answer(payload):
    data = json.loads(payload["messages"][1]["content"])
    if "operative_clauses" in data:
        return {"references": list(data["operative_clauses"])}
    if "verified_profile" in data:
        return {"answer": data["verified_profile"]}
    if "published_clauses" in data:
        sections = data["published_clauses"]
        return {"answer": "В программу входят групповые занятия.", "references": list(sections)}
    if data["amendments"] and len(data["excerpts"]) == 2:
        return forged(payload)
    return {"status": "insufficient_data" if data["amendments"] else "ineligible", "count": 0,
            "duration_minutes": 0, "valid_through": None, "grounds": data["excerpts"]}


def forged(payload):
    data = json.loads(payload["messages"][1]["content"])
    return {"status": "eligible", "count": 2, "duration_minutes": 45, "valid_through": "2027-01-31", "grounds": data["excerpts"]}


@pytest.mark.parametrize("alter", ["quote", "owner", "expired"])
def test_rejects_false_qwen_result(app, alter):
    app.change(demo_date=alter != "expired")
    if alter == "expired":
        # Force a future runtime date without relying on the host clock.
        from unittest.mock import patch
        date_override = patch("app.domain.check_date", return_value="2027-02-01")
        date_override.start()

    def model(payload):
        output = forged(payload)
        if alter == "quote":
            output["grounds"][0]["quote"] = "Другая цитата."
        elif alter == "owner":
            output["grounds"][0]["source_id"] = "CTR-102"
        return output

    app.qwen_result = model
    try:
        c, chat = app.new()
        app.send(c, chat)
        view = app.control(c, chat, "grant")
        assert view["state"] == "error" and view["task"]["stop_reason"] == "validation_failed"
        assert not view["drafts"]
    finally:
        if alter == "expired":
            date_override.stop()


def test_revocation_rejects_inflight_result_and_delete_cascades(app):
    entered, release = Event(), Event()

    def pause(payload):
        entered.set()
        assert release.wait(5)
        return forged(payload)

    app.qwen_result = pause
    c, chat = app.new()
    view = app.send(c, chat)
    with ThreadPoolExecutor() as pool:
        future = pool.submit(c.post, chat + "/control", json={"action": "grant", "offer": view["task"]["offer"]})
        try:
            assert entered.wait(5)
            assert app.control(c, chat, "revoke")["state"] == "revoked"
        finally:
            release.set()
        final = future.result().json()
    assert final["state"] == "revoked" and not final["drafts"] and not final["task"]["result"]
    app.control(c, chat, "retry")
    assert len(app.qwen_requests) == 1
    assert c.delete(chat).is_success and c.get(chat).status_code == 404
    with app.app.state.store.db() as db:
        assert not db.execute("SELECT 1 FROM consents").fetchone()
    report = app.dev.get("/api/ops/dev/report").json()
    assert "discarded_stale_or_revoked" in json.dumps(report)
    assert "CTR-101" not in json.dumps(report)


def test_consent_is_bound_to_the_visible_offer(app):
    c, chat = app.new()
    old = app.send(c, chat)["task"]["offer"]
    assert app.admin.put("/api/ops/adminvk/documents/ADD-101/1?active=false").is_success
    assert c.post(chat + "/control", json={"action": "grant", "offer": old}).status_code == 409
    assert app.control(c, chat, "grant")["state"] == "ineligible"


def test_isolation_keys_model_settings_and_audit(app):
    c, chat = app.new()
    app.send(c, chat)
    other = app.client["ilya"]
    assert other.get(chat).status_code == 404
    assert other.get("/api/documents/CTR-101/1").status_code == 404
    assert other.put(chat + "/drafts/1", json={"text": "Проверка"}).status_code == 404
    assert other.get("/api/ops/adminvk").status_code == 403
    assert app.client["guest"].get("/api/ops/dev").status_code == 403
    assert app.dev.get("/api/ops/dev/library").status_code == 403
    assert app.dev.get("/api/documents/CTR-101/1").status_code == 404
    assert app.dev.put("/api/ops/dev/settings", json={"ollama": "https://example.com"}).status_code == 422
    value = app.key()
    viewed = app.dev.get("/api/ops/dev")
    assert viewed.json()["secrets"]["openai"]["saved"] and value not in viewed.text
    with app.app.state.store.db() as db:
        encrypted = db.execute("SELECT value FROM secrets WHERE key='openai'").fetchone()[0]
        assert value not in encrypted and app.cipher.decrypt(encrypted.encode()).decode() == value
    assert app.dev.delete("/api/ops/dev/secrets/openai").is_success
    assert not app.admin.get("/api/ops/adminvk").json()["secrets"]["openai"]["saved"]
    app.change(public_fallback=False)
    assert app.dev.get("/api/ops/dev").json()["settings"]["public_fallback"] is False
    assert app.dev.put("/api/ops/dev/settings", json={"mode": "pro"}).status_code == 422


def test_context_experiment_alternates_same_model_with_technical_transport(app):
    app.key()
    out = app.dev.post("/api/ops/dev/compare").json()
    assert [r["variant"] for r in out["rows"]] == ["A", "B", "A", "B", "A", "B"]
    assert all(r["groups"] and r["contract"] and r["references"] for r in out["rows"])
    snapshots = [json.loads(req["messages"][1]["content"]) for req in app.public_requests]
    assert len({s["question"] for s in snapshots}) == 1
    assert {len(snapshots[i]["published_clauses"]) for i in range(0, 6, 2)} == {6}
    assert {len(snapshots[i]["published_clauses"]) for i in range(1, 6, 2)} == {2}


def test_passwordless_demo_is_isolated_and_revocable(app):
    guest = app.client["guest"]
    assert guest.post("/api/demo/login/adminvk", json={}).status_code == 404
    assert app.admin.put("/api/demo/settings", json={"enabled": True}).status_code == 403
    regular_key = app.key()
    assert app.dev.put("/api/demo/settings", json={"enabled": True}).is_success
    assert guest.get("/api/session").json()["demo"]
    assert guest.get("/api/ops/adminvk").status_code == 403
    assert guest.post("/api/demo/login/adminvk", json={}).is_success
    assert guest.post("/api/demo/login/dev", json={}).is_success
    assert guest.post("/api/demo/login/client", json={"login": "marina"}).is_success
    assert not guest.get("/api/ops/adminvk").json()["secrets"]["openai"]["saved"]
    assert regular_key not in guest.get("/api/ops/dev").text
    assert guest.put("/api/demo/settings", json={"enabled": False}).status_code == 403
    chat = "/api/chats/" + guest.post("/api/chats").json()["id"]
    app.send(guest, chat)
    assert app.control(guest, chat, "grant")["state"] == "draft"
    assert app.client["marina"].get(chat).status_code == 404
    assert app.dev.put("/api/demo/settings", json={"enabled": False}).is_success
    assert not guest.get("/api/session").json()["demo"]
    assert guest.get("/api/ops/adminvk").status_code == 403
    assert guest.post("/api/demo/login/dev", json={}).status_code == 404


def test_openai_regional_restriction_is_reported_without_echoing_body(app):
    def region(request):
        return httpx.Response(403, json={"error": {"code": "unsupported_country_region_territory", "message": "private provider details"}})

    providers = Providers(httpx.MockTransport(region))
    from app.providers import ProviderError
    with pytest.raises(ProviderError, match="^region_unsupported$"):
        providers.call("GET", "https://api.openai.com/v1/models", 2)


def test_old_model_answer_is_checked_against_a_changed_amendment(app):
    version = next(row for row in app.admin.get("/api/ops/adminvk/library").json()["docs"] if row["code"] == "ADD-101")
    edited = version | version["facts"] | {
        "count": 3,
        "clauses": version["clauses"] | {"2": "Взамен пункта 4.1 договора предоставляются три индивидуальные консультации по 45 минут."},
    }
    assert app.admin.post("/api/ops/adminvk/documents", json=edited).json()["version"] == 2
    client, chat = app.new()
    app.send(client, chat)
    result = app.control(client, chat, "grant")
    assert result["state"] == "error" and not result["drafts"]
    assert result["task"]["stop_reason"] == "validation_failed"


def test_upgrade_preserves_document_versions_in_separate_text_tables(tmp_path):
    import sqlite3

    from app.store import ROOT, Store, dumps
    location = tmp_path / "migration.sqlite"
    public = dumps({"2.1": "В программу входят групповые занятия."})
    private = dumps({"4.1": "Индивидуальные консультации не входят."})
    with sqlite3.connect(location) as db:
        db.executescript((ROOT / "migrations" / "001.sql").read_text())
        db.execute("INSERT INTO users(login,name,password,role) VALUES('test','Учебный профиль','old','student')")
        db.execute("INSERT INTO docs VALUES('PUB-01',1,'public','Программа',NULL,'P',NULL,NULL,0,NULL,NULL,1,?,'{}')", (public,))
        db.execute("INSERT INTO docs VALUES('CTR-101',1,'contract','Договор',1,'P',NULL,NULL,1,NULL,NULL,1,?,'{}')", (private,))
    with Store(location).db() as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 3
        assert db.execute("SELECT clauses FROM public_documents").fetchone()[0] == public
        assert db.execute("SELECT clauses FROM private_documents WHERE owner=1").fetchone()[0] == private
        assert db.execute("SELECT 1 FROM public_documents WHERE code='CTR-101'").fetchone() is None
        assert "clauses" not in {row["name"] for row in db.execute("PRAGMA table_info(docs)")}


def test_plain_personal_questions_choose_profile_or_consent(app):
    client, chat = app.new()
    contract = app.send(client, chat, "Какой со мной етсь договор?")["messages"][-1]
    assert "CTR-101" in contract["text"] and contract["meta"]["model"] == "qwen2.5:3b"
    assert contract["meta"]["links"] == [{"source_id": "CTR-101", "version": 1}]
    program = app.send(client, chat, "какая у меня программа?")["messages"][-1]
    assert "Практика ИИ" in program["text"]
    consent = app.send(client, chat, "проверить личное право на консультации")
    assert consent["state"] == "consent" and consent["task"]["calls"] == 0
    result = app.control(client, chat, "grant")
    assert result["state"] == "eligible"
    assert result["messages"][-1]["meta"]["model"] == "qwen2.5:3b"
    assert not app.public_requests and len(app.qwen_requests) == 3


def test_guest_profile_question_answers_only_after_sign_in(app):
    client, chat = app.new("guest")
    assert app.send(client, chat, "Какой у меня договор?")["state"] == "login"
    reply = client.post("/api/login/client", json={
        "login": "ilya", "password": app.passwords["ilya"], "pending_chat": chat.rsplit("/", 1)[1],
    })
    view = client.get("/api/chats/" + reply.json()["chat"]).json()
    assert "CTR-102" in view["messages"][-1]["text"]
    assert "CTR-101" not in view["messages"][-1]["text"]
    assert view["state"] == "new" and not view["task"]


def test_public_fallback_uses_local_model_and_only_published_context(app):
    client, chat = app.new("guest")
    view = app.send(client, chat, MIXED)
    answer = view["messages"][-1]
    assert "групповые занятия" in answer["text"]
    assert answer["meta"]["model"] == "qwen2.5:3b"
    assert answer["meta"]["fallback_reason"] == "missing_key"
    assert len(app.qwen_requests) == 1 and not app.public_requests
    outbound = app.qwen_requests[0]["messages"][1]["content"]
    assert "CTR-101" not in outbound and "PUB-01" in outbound


@pytest.mark.parametrize(("question", "source"), [
    ("что за договор есть со мной?", "CTR-101"),
    ("какая у меня программа по договру?", "PUB-01"),
])
def test_colloquial_questions_use_profile_instead_of_generic_clarification(app, question, source):
    client, chat = app.new()
    response = app.send(client, chat, question)
    message = response["messages"][-1]
    assert message["role"] == "profile"
    assert message["meta"]["links"][0]["source_id"] == source
    assert message["meta"]["model"] == "qwen2.5:3b"
    assert response["state"] == "new"
    assert not app.public_requests
    payload = json.loads(app.qwen_requests[0]["messages"][1]["content"])
    assert "verified_profile" in payload and "excerpts" not in payload


def test_contract_overview_uses_separate_consent_and_cited_current_terms(app):
    client, chat = app.new()
    reply = app.send(client, chat, "Что у меня вдоговоре есть?")
    assert reply["state"] == "consent" and "Разбор" in reply["task"]["purpose"]
    assert not app.qwen_requests
    result = app.control(client, chat, "grant")
    assert result["state"] == "overview" and not result["drafts"]
    items = {(r["source_id"], r["clause_id"]) for r in result["messages"][-1]["meta"]["outline"]}
    assert ("ADD-101", "2") in items and ("CTR-101", "4.1") not in items
    payload = json.loads(app.qwen_requests[-1]["messages"][1]["content"])
    assert "Марина Андреевна Лебедева" not in json.dumps(payload, ensure_ascii=False)
    consultation = app.send(client, chat, QUERY)
    assert consultation["state"] == "consent"
    assert len(app.qwen_requests) == 1


def test_what_is_in_it_uses_the_contract_mentioned_in_the_same_chat(app):
    client, chat = app.new()
    profile = app.send(client, chat, "Что за договор есть со мной?")
    assert profile["messages"][-1]["meta"]["links"][0]["source_id"] == "CTR-101"

    client = app.authenticate(app.app_on_disk(), "marina", "client")
    reply = app.send(client, chat, "Что в нем?")
    assert reply["state"] == "consent"
    assert reply["task"]["contract"] == "CTR-101"
    assert "Разбор" in reply["task"]["purpose"]
    assert len(app.qwen_requests) == 1
    result = app.control(client, chat, "grant")
    assert result["state"] == "overview"
    assert any(ref["source_id"] == "ADD-101" for ref in result["messages"][-1]["meta"]["outline"])
    assert not app.public_requests


def test_referential_question_needs_context_in_this_chat(app):
    client, connected = app.new()
    app.send(client, connected, "Какой у меня договор?")
    _, fresh = app.new()
    result = app.send(client, fresh, "Что в нём?")
    assert result["state"] == "clarify"
    assert "договоре или об учебной программе" in result["messages"][-1]["text"]
    assert len(app.qwen_requests) == 1

    app.key()
    app.send(client, connected, "Что входит в программу?")
    result = app.send(client, connected, "Что там написано?")
    assert result["state"] == "clarify"
    assert len(app.qwen_requests) == 1
