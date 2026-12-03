import json
import re
from datetime import date
from uuid import uuid4

from .seed import DEMO_DATE
from .store import dumps

QUESTIONS = {
    "groups": ("Что входит в программу?", ("2.1",)),
    "conditions": ("По каким условиям назначаются индивидуальные консультации и сколько консультаций в одном обращении?", ("3.2",)),
    "combined": ("Что входит в программу и от чего зависит возможность индивидуальной консультации?", ("2.1", "3.2")),
    "schedule": ("Сколько длится программа и когда открываются материалы?", ("1.1",)),
    "recordings": ("Сколько доступны записи групповых занятий?", ("4.1",)),
    "equipment": ("Какое оборудование и ПО нужны для занятий?", ("5.1",)),
    "final": ("Что учащиеся делают в конце программы?", ("6.1",)),
}

PRIVATE = re.compile(r"\b(?:мне|меня|мной|мой|мо[её]м|моем|моего|моему|мою|мои|моя|свой|своему|моим|моих)\b|\bличн\w*\s+(?:право|договор|услови)|по договору|дополнени|\bctr-|\badd-|составь|черновик|поручени", re.I)
CONTINUATION = re.compile(r"^(?:а |и |тогда |да,? |проверь снова|повтори|уточни)", re.I)


def topic(text, allow_rules=False):
    text = text.lower().strip(" ?!.")
    if text.startswith("а "):
        text = text[2:]
    exact = {
        "что входит в программу": "groups",
        "что включает программа": "groups",
        "есть ли групповое обучение": "groups",
        "есть ли групповые занятия": "groups",
        "от чего зависит возможность индивидуальной консультации": "conditions",
        "как назначаются индивидуальные консультации": "conditions",
        "что входит в программу и от чего зависит возможность индивидуальной консультации": "combined",
    }
    for key, (question, _) in QUESTIONS.items():
        exact[question.lower().rstrip("?")] = key
    if text in exact:
        return exact[text]
    if not allow_rules:
        return None
    for pattern, key in (
        (r"сколько.*(?:длит|недель)|когда.*материал", "schedule"),
        (r"записи.*заняти|сколько.*записи", "recordings"),
        (r"компьютер|оборудование|браузер|установка", "equipment"),
        (r"итогов|в конце программ|сертификат", "final"),
        (r"группов|что входит|что включено", "groups"),
        (r"услови.*консультац|как.*консультац|сколько.*обращен", "conditions"),
    ):
        if re.search(pattern, text):
            return key
    return None


def is_contract_reference(text):
    normalized = text.lower().replace("ё", "е").strip(" ?!.")
    return bool(re.fullmatch(
        r"(?:а\s+)?(?:что|что именно|какие условия)\s+(?:в нем|там)(?:\s+(?:есть|указано|написано|предусмотрено))?"
        r"|(?:а\s+)?расскажи(?:те)?\s+(?:про него|о нем|что в нем)"
        r"|(?:а\s+)?что\s+(?:есть|указано|написано|предусмотрено)\s+(?:в нем|там)",
        normalized,
    ))


def profile_intent(text):
    if not PRIVATE.search(text) or re.search(r"консультац|черновик|право", text, re.I):
        return None
    text = re.sub(r"\b(в|по)(?=договор)", r"\1 ", text, flags=re.I)
    identifying = re.search(
        r"\b(?:како[йея]|какая|какие|что\s+за|покажи(?:те)?|открой(?:те)?|где|посмотреть|номер)\b",
        text, re.I,
    )
    if identifying and re.search(r"программ", text, re.I):
        return "program"
    if not re.search(r"договор", text, re.I):
        return None
    if re.search(r"\bчто\b.*\b(?:в\s+(?:мо[её]м\s+)?договоре|входит|указано|написано|предусмотрено)\b", text, re.I):
        return "contract_contents"
    return "contracts" if identifying else None


def profile_answer(db, user, section):
    contracts = db.execute(
        "SELECT code, title, version, program FROM docs WHERE owner=? AND kind='contract' AND active=1 ORDER BY code",
        (user["id"],),
    ).fetchall()
    if section == "contracts":
        if not contracts:
            return "В вашем профиле пока нет действующего договора.", []
        names = ", ".join(f"{row['title']} (версия {row['version']})" for row in contracts)
        return "В вашем профиле: " + names + ".", [
            {"source_id": row["code"], "version": row["version"]} for row in contracts
        ]
    codes = {row["program"] for row in contracts}
    cards = [row for row in db.execute(
        "SELECT code, title, version, program FROM docs WHERE kind='public' AND active=1 ORDER BY code"
    ) if row["program"] in codes]
    if not codes:
        return "В вашем профиле пока не указана программа обучения.", []
    titles = [row["title"].removeprefix("Открытая карточка ").strip("«»") for row in cards]
    names = ", ".join(f"«{title}»" for title in dict.fromkeys(titles)) or ", ".join(sorted(codes))
    return "Ваша программа обучения: " + names + ".", [
        {"source_id": row["code"], "version": row["version"]} for row in cards
    ]


def classify(text, has_task):
    personal = bool(PRIVATE.search(text) or (has_task and CONTINUATION.search(text) and not topic(text)))
    if personal:
        parts = re.split(r"[?;\n]|(?<=[.!])\s+|,\s*(?:а\s+)?|\s+(?:и|а)\s+(?=проверь|по моему|мне|что входит)", text)
        safe = next((key for part in parts if not PRIVATE.search(part) and (key := topic(part))), None)
        private_only = bool(profile_intent(text) or re.search(r"консультац|дополнени|составь|черновик|снова|повтор", text, re.I))
        suggests_mixed = bool(re.search(r"что входит в программ|групповые занятия|общие услови", text, re.I))
        return safe, private_only and (not suggests_mixed or bool(safe)), suggests_mixed and not safe or not private_only
    public = topic(text, allow_rules=True)
    return public, False, not bool(public)


def row_doc(row):
    data = dict(row)
    data["clauses"] = json.loads(data["clauses"])
    data["facts"] = json.loads(data["facts"])
    return data


def references(doc, clauses=None):
    return [{"source_id": doc["code"], "version": doc["version"], "clause_id": key, "quote": value}
            for key, value in doc["clauses"].items() if clauses is None or key in clauses]


def public_context(db, key, full=False):
    question, clauses = QUESTIONS[key]
    published = [row_doc(row) for row in db.execute("SELECT * FROM public_documents WHERE active=1 ORDER BY code")]
    card = next((doc for doc in published if doc["code"] == "PUB-01"), None)
    return question, references(card, None if full else clauses) if card else []


def model_routes(settings):
    return {"public": settings["gpt"], "local": settings["qwen"], "public_fallback": settings["public_fallback"],
            "public_on": settings["public_on"], "private_on": settings["private_on"]}


def check_date(settings, training):
    return DEMO_DATE if training and settings["demo_date"] else date.today().isoformat()


def task_context(db, user, task, settings):
    columns = "code, version, kind, title, owner, program, related, replaces, signed, starts, ends"
    contracts = [dict(r) for r in db.execute(
        f"SELECT {columns} FROM docs WHERE owner=? AND active=1 AND kind='contract' ORDER BY code", (user["id"],))]
    chosen = task.get("contract")
    contract = next((d for d in contracts if d["code"] == chosen), None) if chosen else next(iter(contracts), None)
    docs = []
    if contract:
        docs = [contract] + [dict(r) for r in db.execute(
            f"SELECT {columns} FROM docs WHERE owner=? AND kind='addendum' AND related=? AND program=? AND active=1 ORDER BY code",
            (user["id"], contract["code"], contract["program"]))]
    scope = {
        "date": check_date(settings, user["training"]), "sources": [[d["code"], d["version"]] for d in docs],
        "purpose": ("Разбор действующих условий договора" if task.get("analysis_kind") == "overview"
                    else "Проверка права на индивидуальную консультацию"), "local_model": settings["qwen"],
        "local_address": settings["ollama"],
    }
    visible = [{"code": d["code"], "title": d["title"], "version": d["version"], "kind": d["kind"]} for d in docs]
    return scope, docs, visible, [{"code": d["code"], "title": d["title"]} for d in contracts]


def load_private_terms(db, owner_id, selected):
    return [row_doc(db.execute(
        "SELECT * FROM private_documents WHERE code=? AND version=? AND owner=?",
        (item["code"], item["version"], owner_id)).fetchone()) for item in selected]


def applicable_addenda(scope, docs):
    return [doc for doc in docs if doc["kind"] == "addendum" and doc["signed"] and doc["replaces"] == "4.1"
            and doc["starts"] and doc["ends"] and doc["starts"] <= scope["date"] <= doc["ends"]]


def result(status, items=(), count=0, duration=0, through=None):
    return {"status": status, "count": count, "duration_minutes": duration, "valid_through": through, "grounds": list(items)}


def overview_excerpts(scope, docs):
    if not docs:
        return []
    contract = docs[0]
    active = [doc for doc in docs[1:] if doc["signed"] and doc["starts"] and doc["ends"]
              and doc["starts"] <= scope["date"] <= doc["ends"]
              and doc["replaces"] in contract["clauses"] and doc["clauses"]]
    replacements = {doc["replaces"] for doc in active if sum(x["replaces"] == doc["replaces"] for x in active) == 1}
    main = [ref for ref in references(contract) if ref["clause_id"] not in replacements]
    for doc in active:
        if doc["replaces"] in replacements:
            main.extend(references(doc))
    return main


def reference_key(ref):
    return f"{ref['source_id']}@{ref['version']}#{ref['clause_id']}"


def evidence_for(scope, docs):
    if not docs:
        return [], result("insufficient_data")
    contract = docs[0]
    base = references(contract, ["4.1"])
    active = applicable_addenda(scope, docs)
    if not base or len(active) > 1:
        return base, result("insufficient_data", base)
    if active:
        amendment = active[0]
        extra = references(amendment, ["2", "3"])
        if len(extra) != 2 or not valid_terms(amendment):
            return base + extra, result("insufficient_data", base + extra)
        return base + extra, result("eligible", base + extra, amendment["facts"]["count"],
                                      amendment["facts"]["duration_minutes"], amendment["ends"])
    if not valid_terms(contract):
        return base, result("insufficient_data", base)
    count = contract["facts"]["count"]
    return base, result("eligible" if count else "ineligible", base, count,
                        contract["facts"]["duration_minutes"])


def valid_terms(doc):
    count = doc["facts"].get("count")
    minutes = doc["facts"].get("duration_minutes")
    text = doc["clauses"].get("2" if doc["kind"] == "addendum" else "4.1", "").lower()
    if not count:
        return count == 0 and minutes == 0 and doc["kind"] == "contract" and "консультации не входят" in text
    numbers = {1: "одн[ау]", 2: "две", 3: "три", 4: "четыре", 5: "пять"}
    numerals = f"(?:{count}|{numbers[count]})" if count in numbers else str(count)
    valid = bool(re.search(rf"\b{numerals}\s+(?:индивидуальн\w+\s+)?консультаци", text)
                 and re.search(rf"\b{minutes}\s+минут", text))
    if doc["kind"] == "contract":
        return valid
    dates = doc["clauses"].get("3", "")
    return valid and contains_date(dates, doc["starts"]) and contains_date(dates, doc["ends"])


def contains_date(text, iso):
    if not iso:
        return False
    d = date.fromisoformat(iso)
    months = "января февраля марта апреля мая июня июля августа сентября октября ноября декабря".split()
    return any(value in text for value in (iso, d.strftime("%d.%m.%Y"), f"{d.day} {months[d.month-1]} {d.year}"))


def validated(answer, expected):
    if not isinstance(answer, dict) or set(answer) != set(expected):
        return False
    keys = ("status", "count", "duration_minutes", "valid_through")
    if any(type(answer[key]) is not type(expected[key]) or answer[key] != expected[key] for key in keys):
        return False
    grounds = answer["grounds"]
    return isinstance(grounds, list) and sorted(map(dumps, grounds)) == sorted(map(dumps, expected["grounds"]))


def active_consent(db, chat, user, task, scope):
    return db.execute(
        "SELECT id FROM consents WHERE chat=? AND owner=? AND task=? AND scope=? AND revoked IS NULL ORDER BY rowid DESC LIMIT 1",
        (chat, user["id"], task["id"], dumps(scope))).fetchone()


def new_task(text, contract=None):
    return {"id": uuid4().hex, "contract": contract, "scope": None, "result": None,
            "want_draft": bool(re.search(r"составь|черновик|помоги.*запрос|подготовь.*запрос", text, re.I)),
            "preferences": {}, "run": None}


def draft_body(task, user):
    result = task["result"]
    pref = task["preferences"]
    source = result["grounds"][-2] if len(result["grounds"]) > 1 else result["grounds"][0]
    timing = f" Продолжительность консультации — {result['duration_minutes']} минут."
    topic_line = f"\nТема занятия: {pref['topic']}." if pref.get("topic") else ""
    when = f"\nУдобное время: {pref['time']}." if pref.get("time") else ""
    signature = f"\n\nС уважением,\n{user['name']}" if pref.get("signature") else ""
    return (f"Кому: Учебный центр\nТема: Запрос на индивидуальную консультацию\n\n"
            f"Здравствуйте! Прошу предоставить одну индивидуальную консультацию.{timing}"
            f"\nОснование: {source['source_id']}, версия {source['version']}, пункт {source['clause_id']}."
            f"{topic_line}{when}{signature}")


def add_draft(db, chat, task, consent, body):
    version = db.execute("SELECT coalesce(max(version),0)+1 FROM drafts WHERE chat=?", (chat,)).fetchone()[0]
    db.execute("INSERT INTO drafts(chat,version,body,scope,consent) VALUES(?,?,?,?,?)",
               (chat, version, body, dumps(task["scope"]), consent))


def message(db, chat, role, text, **meta):
    db.execute("INSERT INTO messages(chat,role,text,meta) VALUES(?,?,?,?)", (chat, role, text, dumps(meta)))
