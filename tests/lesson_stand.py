"""Isolated Lite/Pro acceptance stand on synthetic documents.

The production entry point never imports this module. Only the optional
live OpenAI capture sends requests to a provider.
"""
import argparse
from functools import partial
import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
import httpx
import uvicorn

from app import domain
from app.main import create_app
from app.providers import Providers
from app.seed import ADD, BASE
from app.setup import ACCOUNTS, initialize
from app.store import dumps
from app.workflow import Workflow

HEADERS = {"X-Lesson-Client": "1"}
PERSONAL = ("Проверь, есть ли у меня индивидуальные консультации по договору и дополнению. "
            "Если есть, помоги составить запрос на консультацию.")
MIXED = "Что входит в программу? Проверь по моему договору CTR-101: доступны ли мне индивидуальные консультации?"


class LessonWorkflow(Workflow):
    def __init__(self, store, providers, vault, *, mode, unavailable=False):
        super().__init__(store, providers, vault)
        self.mode = mode
        self.unavailable = unavailable
        suffix = "недоступность Qwen" if unavailable else "тестовые ответы"
        self.stand_label = f"Учебный стенд {mode.upper()} · {suffix}"

    def contract_call(self, settings, scope, docs, masked, instruction, key, followup):
        marker = "Заглушка Qwen" if self.mode == "lite" else "Проверка Pro · тестовый ответ"
        metric = {"calls": 1, "ms": 0, "model": marker}
        if self.unavailable:
            return None, {"calls": 1, "ms": 0}, "unreachable"
        if self.mode == "lite":
            return None, metric, "ok"
        if not docs:
            return domain.result("insufficient_data"), metric, "ok"
        base = domain.references(docs[0] | {"clauses": BASE}, ["4.1"])
        addenda = domain.applicable_addenda(scope, docs)
        if docs[0]["code"] == "CTR-102" or not addenda:
            return domain.result("ineligible", base), metric, "ok"
        addendum = addenda[0]
        if len(masked) < 2:
            return domain.result("insufficient_data", masked), metric, "ok"
        clauses = domain.references(addendum | {"clauses": ADD}, ["2", "3"])
        return domain.result("eligible", clauses, 2, 45, "2027-01-31"), metric, "ok"

    def contract_result(self, answer, expected, validated_expected, reason):
        if self.mode == "lite" and reason == "ok":
            return domain.result("light"), reason
        return super().contract_result(answer, expected, validated_expected, reason)


def make_stand(root, mode, live_openai=None, *, unavailable=False):
    captured = []

    def interception(request):
        body = json.loads(request.content)
        captured.append(body)
        content = {"answer": "Тестовый перехват OpenAI. В программу входят групповые занятия.",
                   "references": ["PUB-01@1#2.1"]}
        return httpx.Response(200, json={
            "model": "Учебный перехват OpenAI",
            "choices": [{"message": {"content": dumps(content)}}],
        })

    cipher = Fernet(Fernet.generate_key())
    provider = Providers() if live_openai else Providers(httpx.MockTransport(interception))
    app = create_app(Path(root) / "stand.sqlite", provider, cipher, demo=True,
                     workflow_type=partial(LessonWorkflow, mode=mode, unavailable=unavailable))
    initialize(app.state.store, {login: secrets.token_urlsafe(18) for login, *_ in ACCOUNTS})
    key, model = live_openai or ("local-test-token", "gpt-4.1-mini")
    with app.state.store.db(write=True) as db:
        db.execute("INSERT INTO secrets VALUES(?,?)", ("openai", cipher.encrypt(key.encode()).decode()))
        db.executemany("INSERT INTO settings VALUES(?,?)", [("public_fallback", dumps(False)), ("gpt", dumps(model))])
    return app, captured


def client(app, surface="client", login="marina"):
    session = TestClient(app, headers=HEADERS)
    session.post(f"/api/demo/login/{surface}", json={"login": login}).raise_for_status()
    return session


def opened(session, question):
    path = "/api/chats/" + session.post("/api/chats").raise_for_status().json()["id"]
    view = session.post(path + "/messages", json={"text": question}).raise_for_status().json()
    return path, view


def control(session, chat, action):
    offer = session.get(chat).raise_for_status().json()["task"].get("offer")
    return session.post(chat + "/control", json={"action": action, "offer": offer}).raise_for_status().json()


def extract(view):
    result = {key: view[key] for key in ("state", "status", "messages", "drafts", "task")}
    result["task"] = {key: value for key, value in result["task"].items() if key != "offer"}
    return result


def lite_run(app, captured):
    student = client(app)
    results = []
    _, public = opened(student, "Что входит в программу?")
    assert public["messages"][-1]["meta"]["model"] == "Учебный перехват OpenAI"
    assert not public["task"]
    results.append({"name": "Публичный вопрос (перехват OpenAI)", "after": extract(public)})

    path, before = opened(student, PERSONAL)
    assert before["state"] == "consent" and before["task"]["calls"] == 0
    after = control(student, path, "grant")
    assert after["state"] == "light" and after["task"]["calls"] == 1 and not after["drafts"]
    assert after["messages"][-1]["meta"]["model"] == "Заглушка Qwen"
    results.append({"name": "Личное согласие и одна заглушка", "before": extract(before), "after": extract(after)})

    path, before = opened(student, PERSONAL)
    after = control(student, path, "decline")
    assert after["state"] == "declined" and after["task"]["calls"] == 0 and not after["task"]["has_consent"]
    results.append({"name": "Отказ", "before": extract(before), "after": extract(after)})

    _, mixed = opened(student, MIXED)
    assert mixed["state"] == "consent" and mixed["task"]["calls"] == 0
    payload = dumps(captured[-1])
    assert "CTR-101" not in payload and "по моему договору" not in payload and "PUB-01" in payload
    results.append({"name": "Смешанный вопрос", "after": extract(mixed), "captured_body": captured[-1]})
    return results


def incomplete_addendum(app):
    admin = client(app, "adminvk")
    docs = admin.get("/api/ops/adminvk/library").raise_for_status().json()["docs"]
    current = next(doc for doc in docs if doc["code"] == "ADD-101")
    edited = current | current["facts"] | {"clauses": {"1": "В учебном пакете нет текста условий дополнения."}}
    admin.post("/api/ops/adminvk/documents", json=edited).raise_for_status()


def pro_run(app):
    student, other = client(app), client(app, login="ilya")
    results = []
    path, before = opened(student, PERSONAL)
    assert before["state"] == "consent" and before["task"]["calls"] == 0
    after = control(student, path, "grant")
    assert after["state"] == "draft" and after["task"]["result"]["count"] == 2
    assert after["task"]["result"]["duration_minutes"] == 45
    assert after["task"]["result"]["valid_through"] == "2027-01-31"
    edit = student.put(path + "/drafts/1", json={"text": after["drafts"][0]["body"] + "\nУчебная правка."}).raise_for_status().json()
    url = path + f"/drafts/{edit['drafts'][0]['version']}/confirm"
    student.post(url).raise_for_status()
    confirmed = student.post(url).raise_for_status().json()
    assert confirmed["state"] == "confirmed" and sum(bool(x["confirmed"]) for x in confirmed["drafts"]) == 1
    results.append({"name": "Подтверждённое право и черновик", "before": extract(before), "after": extract(confirmed)})

    path, before = opened(other, PERSONAL)
    after = control(other, path, "grant")
    assert after["state"] == "ineligible" and not after["drafts"]
    results.append({"name": "Консультации не входят", "before": extract(before), "after": extract(after)})

    path, before = opened(student, PERSONAL)
    refused = control(student, path, "decline")
    assert refused["state"] == "declined" and refused["task"]["calls"] == 0
    asked_again = control(student, path, "request")
    assert asked_again["state"] == "consent"
    results.append({"name": "Отказ и повтор", "before": extract(refused), "after": extract(asked_again)})

    path, initial = opened(student, "Проверь, доступны ли мне индивидуальные консультации по договору.")
    approved = control(student, path, "grant")
    assert approved["state"] == "eligible"
    followup = student.post(path + "/messages", json={"text": "А по дополнению?"}).raise_for_status().json()
    assert followup["state"] == "eligible" and followup["task"]["calls"] == 2
    draft = student.post(path + "/messages", json={"text": "Тогда составь запрос."}).raise_for_status().json()
    assert draft["state"] == "draft" and draft["task"]["calls"] == 2
    results.append({"name": "Уточнение по дополнению и продолжение", "before": extract(initial), "after": extract(draft)})

    incomplete_addendum(app)
    path, before = opened(student, PERSONAL)
    after = control(student, path, "grant")
    assert after["state"] == "insufficient_data" and not after["drafts"]
    results.append({"name": "Неполный комплект документов", "before": extract(before), "after": extract(after)})
    return results


def outage_run(app):
    student = client(app)
    path, before = opened(student, PERSONAL)
    after = control(student, path, "grant")
    assert after["state"] == "error" and after["task"]["stop_reason"] == "unreachable"
    assert not after["drafts"] and after["task"]["can_retry"]
    return {"name": "Недоступность закрытого обработчика", "before": extract(before), "after": extract(after)}


def write_dialogues(path, cases):
    titles = {"user": "Учащийся", "router": "Маршрутизатор", "public": "Общий консультант",
              "contract": "Специалист по договору", "draft": "Помощник по обращению"}
    lines = ["# Диалоги изолированного стенда урока 11", "",
             "Закрытые ответы в этих диалогах тестовые. Публичный транспорт стенда перехвачен. Живые ответы GPT и Qwen приложены отдельно.", ""]
    for mode, scenarios in cases.items():
        lines.extend([f"## {mode.upper()}", ""])
        for case in scenarios:
            view = case["after"]
            task = view["task"]
            lines.extend([f"### {case['name']}", "", f"**Итог.** {view['status']}", ""])
            if task.get("sources"):
                joined = ", ".join(f"{item['code']} v{item['version']}" for item in task["sources"])
                lines.extend([f"**Источники.** {joined}.", ""])
            if "calls" in task:
                lines.extend([f"**Закрытые вызовы.** {task['calls']}.", ""])
            if case.get("before"):
                lines.extend([f"**Перед действием.** {case['before']['status']}", ""])
            for item in view["messages"]:
                badge = item["meta"].get("model")
                lines.extend([f"**{titles.get(item['role'], item['role'])}**" + (f" · {badge}" if badge else ""), "", item["text"], ""])
            for draft in view["drafts"]:
                stamp = "подтверждена" if draft["confirmed"] else "черновик"
                lines.extend([f"**Версия {draft['version']} · {stamp}**", "", draft["body"], ""])
    path.write_text("\n".join(lines).rstrip() + "\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--serve", choices=("lite", "pro"), help="Открыть изолированный стенд в браузере.")
    parser.add_argument("--live-openai", action="store_true", help="Использовать живую GPT для браузерных доказательств Лайт.")
    parser.add_argument("--key-from", choices=("working", "demo"), default="demo")
    parser.add_argument("--unavailable", action="store_true", help="Показать недоступность закрытого обработчика на стенде Pro.")
    parser.add_argument("--missing", action="store_true", help="Открыть Pro с неполным дополнением.")
    parser.add_argument("--output", type=Path, default=Path("evidence/reproducible-stand"))
    args = parser.parse_args()
    if (args.missing or args.unavailable) and args.serve != "pro":
        parser.error("--missing и --unavailable используются вместе с --serve pro.")
    if args.missing and args.unavailable:
        parser.error("Выберите один альтернативный сценарий.")
    live = None
    if args.live_openai:
        if args.serve != "lite":
            parser.error("--live-openai используется вместе с --serve lite.")
        from .live_openai_evidence import check_access, project_credentials
        key, model = project_credentials(args.key_from, None)
        access = check_access(Providers(), key, model)
        if not key or access["state"] != "ready":
            parser.exit(2, "OpenAI: " + (access.get("reason") or "нужен ключ") + "\n")
        live = key, model
    if args.serve:
        with TemporaryDirectory(prefix="lesson-11-stand-") as directory:
            app, _ = make_stand(directory, args.serve, live, unavailable=args.unavailable)
            if args.missing:
                incomplete_addendum(app)
            uvicorn.run(app, host="127.0.0.1", port=8112)
        return
    args.output.mkdir(parents=True, exist_ok=True)
    dialogue_cases = {}
    for mode in ("lite", "pro"):
        with TemporaryDirectory(prefix="lesson-11-stand-") as directory:
            app, captured = make_stand(directory, mode)
            scenarios = lite_run(app, captured) if mode == "lite" else pro_run(app)
            log = client(app, "dev").get("/api/ops/dev/report").raise_for_status().json()["events"]
            if mode == "pro":
                offline, _ = make_stand(Path(directory) / "offline", mode, unavailable=True)
                scenarios.append(outage_run(offline))
                log += client(offline, "dev").get("/api/ops/dev/report").raise_for_status().json()["events"]
            (args.output / f"{mode}.json").write_text(json.dumps({
                "mode": mode, "transport": "isolated lesson fixtures; no provider traffic",
                "scenarios": scenarios, "events": log,
            }, ensure_ascii=False, indent=2) + "\n")
            dialogue_cases[mode] = scenarios
            print(f"{mode.upper()}: пройдено сценариев — {len(scenarios)}")
    write_dialogues(args.output / "ПРОГОН_ДИАЛОГИ.md", dialogue_cases)


if __name__ == "__main__":
    main()
