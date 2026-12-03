import hashlib
import json
import re
from uuid import uuid4

from fastapi import HTTPException

from . import domain as d
from .providers import ProviderError
from .store import config, dumps, prompt, record

PRIVATE_TEXT = {
    "new": "Задайте вопрос о программе или проверьте личные условия.",
    "clarify": "Уточните запрос. Например, задайте отдельный вопрос о программе или попросите проверить личное право на консультации.",
    "login": "Войдите в учебный профиль, чтобы проверить свой договор.",
    "consent": "Подтвердите обработку выбранных версий документов.",
    "checking": "Специалист проверяет условия.",
    "declined": "Обработка остановлена. Чтобы вернуться к поручению, запросите обработку и заново подтвердите согласие.",
    "revoked": "Согласие отозвано. Для новой проверки потребуется согласие.",
    "light": "Выбран локальный маршрут. Здесь будет ответ Qwen после подключения.",
    "overview": "Разбор договора готов.",
    "eligible": "Право на индивидуальные консультации подтверждено.",
    "ineligible": "Индивидуальные консультации по действующим условиям не входят. Уточните у учебного центра возможность изменить условия.",
    "insufficient_data": "Недостаточно данных. Уточните комплект документов у учебного центра.",
    "error": "Обработчик недоступен или вывод не прошёл проверку. Можно повторить проверку.",
    "stale": "Основание изменилось. Запросите проверку заново.",
    "disabled": "Закрытый маршрут отключён в настройках.",
    "draft": "Черновик создан. Отредактируйте или подтвердите выбранную версию.",
    "confirmed": "Подтверждённая версия сохранена в приложении.",
}
REASONS = {
    "missing_key": "Добавьте ключ OpenAI в настройках платформы.",
    "invalid_openai_proxy": "Проверьте локальный адрес LESSON_OPENAI_PROXY в окружении сервера.",
    "proxy_unavailable": "Соединение с прокси OpenAI недоступно.",
    "proxy_dependency_missing": "Установите поддержку SOCKS для прокси OpenAI.",
    "private_disabled": "Закрытый маршрут отключён в настройках.",
    "unreachable": "Соединение с обработчиком недоступно.", "timeout": "Обработчик не успел ответить.",
    "invalid_provider_response": "Обработчик вернул ответ в неожиданном формате.",
    "validation_failed": "Вывод не совпал с действующими условиями и цитатами.",
    "http_404": "На стороне обработчика не найдена настроенная модель или ресурс.",
    "http_401": "Проверьте ключ подключения.",
    "region_unsupported": "OpenAI API недоступен из региона запуска сервера.",
    "context_limit": "Объём источников превысил предел настройки.",
}


def offer_id(task, scope):
    return hashlib.sha256(dumps([task["id"], scope]).encode()).hexdigest()


def pub_error(reason):
    return REASONS.get(reason, f"Обработчик остановил запрос ({reason}).")


class Workflow:
    def __init__(self, store, providers, vault):
        self.store, self.providers, self.vault = store, providers, vault

    @staticmethod
    def chat(db, chat_id, actor):
        row = db.execute("SELECT * FROM chats WHERE id=? AND (owner=? OR (owner IS NULL AND guest=?))",
                         (chat_id, actor.get("id"), actor["token"])).fetchone()
        if not row:
            raise HTTPException(404, "Диалог не найден.")
        return row, json.loads(row["task"]) if row["task"] else None

    @staticmethod
    def save(db, chat_id, state, task):
        db.execute("UPDATE chats SET state=?,task=?,updated=unixepoch() WHERE id=?", (state, dumps(task), chat_id))

    @staticmethod
    def invalidate(db, chat, task):
        task.update(result=None, run=None)
        db.execute("UPDATE drafts SET stale=1 WHERE chat=? AND confirmed IS NULL", (chat,))

    def reconcile(self, db, chat, task, actor, settings):
        scope, docs, shown, contracts = d.task_context(db, actor, task, settings)
        state = chat["state"]
        if task["scope"] is not None and (task["scope"] != scope or not settings["private_on"]):
            self.invalidate(db, chat["id"], task)
            db.execute("UPDATE consents SET revoked=unixepoch() WHERE chat=? AND revoked IS NULL", (chat["id"],))
            task["scope"] = None
            state = "stale" if settings["private_on"] else "disabled"
            self.save(db, chat["id"], state, task)
        return state, scope, docs, shown, contracts

    def view(self, chat_id, actor):
        with self.store.db(write=True) as db:
            chat, task = self.chat(db, chat_id, actor)
            settings = config(db)
            state = chat["state"]
            details = {}
            if task and actor.get("role") == "student":
                state, scope, _, shown, contracts = self.reconcile(db, chat, task, actor, settings)
                consent = d.active_consent(db, chat_id, actor, task, scope)
                details = {"sources": shown, "contracts": contracts, "contract": task.get("contract"),
                           "mode": getattr(self, "stand_label", scope["local_model"]), "date": scope["date"], "purpose": scope["purpose"],
                           "can_retry": state in {"error", "insufficient_data", "light", "checking"} and bool(consent),
                           "has_consent": bool(consent), "result": task["result"], "preferences": task["preferences"],
                           "calls": task.get("calls", 0), "stop_reason": task.get("stop_reason"),
                           "want_draft": task["want_draft"], "offer": offer_id(task, scope) if state == "consent" else None}
            messages = []
            for row in db.execute("SELECT * FROM messages WHERE chat=? ORDER BY id", (chat_id,)):
                meta = json.loads(row["meta"])
                if meta.get("mode") in {"Заглушка Qwen", "Тестовый ответ заглушки"}:
                    continue
                messages.append({"id": row["id"], "role": row["role"], "text": row["text"], "meta": meta})
            drafts = [dict(r) for r in db.execute(
                "SELECT version,body,stale,confirmed FROM drafts WHERE chat=? ORDER BY version DESC", (chat_id,))]
            return {"id": chat_id, "state": state, "status": PRIVATE_TEXT[state], "task": details,
                    "messages": messages, "drafts": drafts, "show_routes": settings["show_routes"],
                    "models": d.model_routes(settings)}

    def public(self, settings, instruction, key, standard, refs):
        if not settings["public_on"]:
            raise ProviderError("public_disabled")
        if not refs:
            raise ProviderError("no_public_source")
        return self.providers.gpt(settings, key, instruction, standard, refs)

    @staticmethod
    def mentioned_contract(db, chat_id, actor, task):
        if actor.get("role") != "student":
            return None
        message = db.execute(
            "SELECT role,meta FROM messages WHERE chat=? AND "
            "(role IN ('profile','public','contract') OR (role='router' AND json_extract(meta,'$.links') IS NOT NULL)) "
            "ORDER BY id DESC LIMIT 1", (chat_id,),
        ).fetchone()
        if not message or message["role"] == "public":
            return None
        meta = json.loads(message["meta"])
        references = meta.get("links", []) + meta.get("outline", [])
        sources = {ref.get("source_id") for ref in references}
        if message["role"] == "contract" and task and task.get("scope"):
            sources.update(code for code, _ in task["scope"].get("sources", []))
        contracts = [row["code"] for row in db.execute(
            "SELECT code FROM docs WHERE owner=? AND kind='contract' AND active=1", (actor["id"],)
        ) if row["code"] in sources]
        if len(contracts) == 1:
            return contracts[0]
        return None

    def speak(self, chat_id, actor, text, preferences=None):
        run = uuid4().hex
        followup = False
        profile_answer = None
        local_key = None
        with self.store.db(write=True) as db:
            chat, task = self.chat(db, chat_id, actor)
            settings = config(db)
            topic, private, clarify = d.classify(text, bool(task) or chat["state"] == "login")
            referential = d.is_contract_reference(text)
            referenced_contract = self.mentioned_contract(db, chat_id, actor, task) if referential else None
            if referenced_contract:
                topic, private, clarify = None, True, False
            profile = d.profile_intent(text) if private else None
            overview = bool(referenced_contract) or profile == "contract_contents"
            if overview:
                profile = None
            d.message(db, chat_id, "user", text)
            db.execute("UPDATE chats SET updated=unixepoch() WHERE id=?", (chat_id,))
            record(db, run, "router", role="Маршрутизатор", public=bool(topic), private=private, clarification=clarify, profile_lookup=profile)
            state = chat["state"]
            if clarify:
                clarification = ("Вы спрашиваете о своём договоре или об учебной программе?"
                                 if referential else PRIVATE_TEXT["clarify"])
                d.message(db, chat_id, "router", clarification)
                if not task:
                    self.save(db, chat_id, "clarify", task)
            if private and actor.get("role") != "student":
                # Keep only a normalized pending intent in the guest session.
                guest_task = d.new_task(text)
                if profile:
                    guest_task["profile_lookup"] = profile
                if overview:
                    guest_task["analysis_kind"] = "overview"
                self.save(db, chat_id, "login", guest_task)
                d.message(db, chat_id, "router", PRIVATE_TEXT["login"])
            if profile and actor.get("role") == "student":
                profile_answer = d.profile_answer(db, actor, profile)
                local_key = self.ollama_key(db, settings)
                if not task and state == "clarify":
                    self.save(db, chat_id, "new", None)
            elif private and actor.get("role") == "student":
                if not task:
                    task = d.new_task(text)
                if referenced_contract:
                    task["contract"] = referenced_contract
                task["analysis_kind"] = "overview" if overview else "consultation"
                wanted_now = not overview and d.new_task(text)["want_draft"]
                if overview:
                    task["want_draft"] = False
                task["want_draft"] |= wanted_now
                if preferences is not None:
                    task["preferences"] = preferences
                state, scope, _, _, _ = self.reconcile(db, chat, task, actor, settings)
                consent = d.active_consent(db, chat_id, actor, task, scope)
                if not settings["private_on"]:
                    state = "disabled"
                elif not consent:
                    state = "consent"
                elif wanted_now and task["result"] and task["result"]["status"] == "eligible":
                    latest = db.execute("SELECT 1 FROM drafts WHERE chat=? AND stale=0 LIMIT 1", (chat_id,)).fetchone()
                    if not latest or preferences is not None:
                        d.add_draft(db, chat_id, task, consent["id"], d.draft_body(task, actor))
                        record(db, run, "draft", role="Помощник по обращению", route="Шаблон", calls=0)
                        state = "draft"
                elif state != "checking":
                    followup = True
                self.save(db, chat_id, state, task)
                if not followup:
                    d.message(db, chat_id, "router", PRIVATE_TEXT[state])
                    record(db, run, "task", state=state, calls=0)
            if topic:
                standard, refs = d.public_context(db, topic)
                instruction = prompt(db, "public")
                key = self.vault(db, "openai")
                local_key = self.ollama_key(db, settings)
        if profile_answer:
            self.profile_reply(chat_id, actor, profile, settings, local_key, profile_answer, run)
        if topic:
            self.public_reply(chat_id, actor, settings, instruction, key, local_key, standard, refs, run)
        if followup:
            self.evaluate(chat_id, actor, "followup", run)
        return self.view(chat_id, actor)

    def ollama_key(self, db, settings):
        return self.vault(db, "ollama") if settings["ollama"] != "http://127.0.0.1:11434" else None

    def profile_reply(self, chat_id, actor, section, settings, key, profile_answer, run=None):
        verified, links = profile_answer
        questions = {"contracts": "Какой у меня договор?", "program": "Какая у меня программа?"}
        question = questions[section]
        metrics = {}
        try:
            if not settings["private_on"]:
                raise ProviderError("private_disabled")
            answer, metrics = self.providers.profile_qwen(settings, key, question, verified)
            model_meta = {"model": metrics.get("model", settings["qwen"])}
            reason = "ok"
        except ProviderError as exc:
            answer = pub_error(exc.args[0])
            model_meta = {"model_note": "Ответ Qwen не получен"}
            metrics, reason = exc.metrics, exc.args[0]
        with self.store.db(write=True) as db:
            self.chat(db, chat_id, actor)
            d.message(db, chat_id, "profile", answer, links=links, route="Ollama · данные профиля", **model_meta)
            record(db, run or uuid4().hex, "profile", route="Ollama", reason=reason, **({"calls": 0} | metrics))

    def public_reply(self, chat_id, actor, settings, instruction, key, local_key, standard, refs, run):
        route = "OpenAI API"
        primary_error = None
        attempts = []
        try:
            try:
                answer, links, metrics = self.public(settings, instruction, key, standard, refs)
            except ProviderError as exc:
                if not settings["public_fallback"] or exc.args[0] in {"public_disabled", "no_public_source"}:
                    raise
                primary_error = exc.args[0]
                attempts.append((route, primary_error, exc.metrics))
                route = "Ollama · резерв"
                answer, links, metrics = self.providers.public_qwen(settings, local_key, instruction, standard, refs)
            reason = "references_valid"
            meta = {"links": links, "route": route, "model": metrics["model"],
                    "fallback_reason": primary_error}
        except ProviderError as exc:
            metrics, reason = exc.metrics, exc.args[0]
            answer = {"no_public_source": "Публичный источник отсутствует.", "public_disabled": "Публичный маршрут выключен."}.get(reason, pub_error(reason))
            if primary_error:
                answer = "Публичный ответ недоступен. OpenAI: " + pub_error(primary_error) + " Ollama: " + pub_error(reason)
            meta = {"route": route, "model_note": "Ответ модели не получен"}
        attempts.append((route, reason, metrics))
        with self.store.db(write=True) as db:
            self.chat(db, chat_id, actor)
            d.message(db, chat_id, "public", answer, **meta)
            sources = [{"type": "public", "version": ref["version"], "clause": ref["clause_id"]} for ref in refs]
            for used_route, outcome, stats in attempts:
                record(db, run, "public", role="Общий консультант", route=used_route,
                       sources=sources, reason=outcome, **({"calls": 0} | stats))

    def control(self, chat_id, actor, action, contract=None, offer=None):
        if actor.get("role") != "student":
            raise HTTPException(403, "Войдите в учебный профиль.")
        if action in {"grant", "retry"}:
            self.evaluate(chat_id, actor, action, offer=offer)
            return self.view(chat_id, actor)
        with self.store.db(write=True) as db:
            chat, task = self.chat(db, chat_id, actor)
            if not task:
                raise HTTPException(409, "Сначала задайте личный вопрос.")
            settings = config(db)
            _, scope, _, _, contracts = self.reconcile(db, chat, task, actor, settings)
            if action == "request":
                state = chat["state"] if d.active_consent(db, chat_id, actor, task, scope) else ("consent" if settings["private_on"] else "disabled")
            elif action in {"decline", "revoke", "contract"}:
                db.execute("UPDATE consents SET revoked=unixepoch() WHERE chat=? AND revoked IS NULL", (chat_id,))
                self.invalidate(db, chat_id, task)
                task["scope"] = None
                if action == "contract":
                    if contract not in {item["code"] for item in contracts}:
                        raise HTTPException(404, "Договор не найден.")
                    task["contract"] = contract
                state = {"decline": "declined", "revoke": "revoked", "contract": "consent"}[action]
            else:
                raise HTTPException(422, "Неизвестное действие.")
            self.save(db, chat_id, state, task)
            d.message(db, chat_id, "router", PRIVATE_TEXT[state])
            record(db, uuid4().hex, "consent", role="Маршрутизатор", state=state, calls=0)
        return self.view(chat_id, actor)

    def evaluate(self, chat_id, actor, action, run=None, offer=None):
        run = run or uuid4().hex
        with self.store.db(write=True) as db:
            chat, task = self.chat(db, chat_id, actor)
            if not task:
                raise HTTPException(409, "Сначала задайте личный вопрос.")
            settings = config(db)
            state, scope, docs, _, _ = self.reconcile(db, chat, task, actor, settings)
            if not settings["private_on"] or (state == "checking" and action != "retry"):
                return
            if action == "grant" and state != "consent":
                return
            if action == "grant" and offer != offer_id(task, scope):
                raise HTTPException(409, "Условия изменились. Перечитайте карточку согласия.")
            consent = d.active_consent(db, chat_id, actor, task, scope)
            if action == "grant":
                consent_id = uuid4().hex
                db.execute("INSERT INTO consents(id,chat,owner,task,scope) VALUES(?,?,?,?,?)",
                           (consent_id, chat_id, actor["id"], task["id"], dumps(scope)))
                record(db, run, "consent", role="Маршрутизатор", state="granted", calls=0)
            elif consent:
                consent_id = consent["id"]
            else:
                self.save(db, chat_id, "consent", task)
                return
            docs = d.load_private_terms(db, actor["id"], docs)
            masked_identity = [v for doc in docs for v in re.findall(r"(?i)(?:CTR|ADD|ДП)-\d+", dumps(doc["clauses"]))]
            profile = [row["name"] for row in db.execute("SELECT name FROM users WHERE role='student'")]
            overview = task.get("analysis_kind") == "overview"
            excerpts, expected = d.evidence_for(scope, docs)
            if overview:
                excerpts = d.overview_excerpts(scope, docs)
            # The local processor only needs the operative clauses. The server
            # retains the superseded clause independently for the final citations.
            active_dates = d.applicable_addenda(scope, docs)
            model_excerpts = excerpts
            if not overview and len(active_dates) == 1:
                model_excerpts = [ref for ref in excerpts if ref["source_id"] == active_dates[0]["code"]]
            masked = [ref | {"quote": redact(ref["quote"], profile + masked_identity)} for ref in model_excerpts]
            validated_expected = expected | {"grounds": masked}
            model_scope = scope | {"amendments": [
                {"source_id": doc["code"], "signed": bool(doc["signed"]), "replaces": doc["replaces"],
                 "valid_from": doc["starts"], "valid_through": doc["ends"]}
                for doc in active_dates
            ]}
            if task.get("scope") != scope:
                self.invalidate(db, chat_id, task)
            task.update(scope=scope, run=run, stop_reason=None)
            self.save(db, chat_id, "checking", task)
            instruction = prompt(db, "contract")
            key = self.ollama_key(db, settings)

        if overview:
            expected, metrics, reason = self.outline_call(settings, key, masked, excerpts)
            answer = None
        else:
            answer, metrics, reason = self.contract_call(settings, model_scope, docs, masked, instruction, key, action == "followup")
            expected, reason = self.contract_result(answer, expected, validated_expected, reason)
        with self.store.db(write=True) as db:
            record(db, run, "contract", role="Специалист по договору", route="Ollama",
                   date=scope["date"], sources=[{"type": doc["kind"], "version": doc["version"]} for doc in docs],
                   reason=reason, **({"calls": 0} | metrics))
            row = db.execute("SELECT * FROM chats WHERE id=? AND owner=?", (chat_id, actor["id"])).fetchone()
            if not row:
                record(db, run, "stop", state="discarded_deleted")
                return
            task = json.loads(row["task"])
            settings = config(db)
            state, current, _, _, _ = self.reconcile(db, row, task, actor, settings)
            active = d.active_consent(db, chat_id, actor, task, current)
            if task.get("run") != run or not active or active["id"] != consent_id or current != scope:
                record(db, run, "stop", state="discarded_stale_or_revoked")
                return
            task["calls"] = task.get("calls", 0) + metrics.get("calls", 0)
            task["run"] = None
            task["stop_reason"] = reason if reason != "ok" else None
            state = expected["status"] if reason == "ok" else "error"
            task["result"] = expected if reason == "ok" else None
            # A new invalid answer cannot retain a previously available draft.
            if state != "eligible":
                db.execute("UPDATE drafts SET stale=1 WHERE chat=? AND confirmed IS NULL", (chat_id,))
            text = PRIVATE_TEXT[state]
            if state == "eligible":
                text += f" Доступно: {answer['count']} × {answer['duration_minutes']} мин."
                if answer["valid_through"]:
                    year, month, day = answer["valid_through"].split("-")
                    text += f" Срок — до {day}.{month}.{year} включительно."
            elif state == "error":
                text += " " + pub_error(reason)
            d.message(db, chat_id, "contract", text,
                      outline=expected["grounds"] if state == "overview" else [],
                      route="Ollama", calls=metrics.get("calls", 0), date=scope["date"],
                      model=metrics.get("model") if reason == "ok" else None,
                      model_note=("Ошибка проверки · " + settings["qwen"] if metrics.get("calls")
                                  else "Модель не вызывалась") if state == "error" else None)
            if state == "eligible" and task["want_draft"]:
                latest = db.execute("SELECT 1 FROM drafts WHERE chat=? AND stale=0 AND consent=?", (chat_id, consent_id)).fetchone()
                if not latest:
                    d.add_draft(db, chat_id, task, consent_id, d.draft_body(task, actor))
                    d.message(db, chat_id, "draft", PRIVATE_TEXT["draft"], route="Шаблон")
                    record(db, run, "draft", role="Помощник по обращению", route="Шаблон", calls=0)
                state = "draft" if not db.execute("SELECT 1 FROM drafts WHERE chat=? AND stale=0 AND confirmed IS NOT NULL AND consent=?",
                                                    (chat_id, consent_id)).fetchone() else "confirmed"
            self.save(db, chat_id, state, task)
            record(db, run, "task", state=state, validation=reason)

    def contract_result(self, answer, expected, validated_expected, reason):
        if answer is not None and not d.validated(answer, validated_expected):
            return None, "validation_failed"
        return expected, reason

    def outline_call(self, settings, key, masked, excerpts):
        if not excerpts:
            return d.result("insufficient_data"), {"calls": 0}, "ok"
        indexed = {d.reference_key(ref): ref for ref in excerpts}
        transmitted = {d.reference_key(ref): ref["quote"] for ref in masked}
        try:
            selected, metrics = self.providers.contract_outline(settings, key, transmitted)
            # Include every provision of a short agreement; use model selection for longer agreements.
            if len(indexed) <= 6:
                selected.extend(ref for ref in indexed if ref not in selected)
            return d.result("overview", [indexed[ref] for ref in selected]), metrics, "ok"
        except ProviderError as exc:
            return None, exc.metrics, exc.args[0]

    def contract_call(self, settings, scope, docs, masked, instruction, key, followup):
        if not docs:
            return d.result("insufficient_data"), {"calls": 0}, "ok"
        try:
            answer, metrics = self.providers.qwen(settings, key, instruction, scope, masked, followup)
            return answer, metrics, "ok"
        except ProviderError as exc:
            return None, exc.metrics, exc.args[0]

    def update_draft(self, chat_id, actor, version, body=None):
        error = None
        with self.store.db(write=True) as db:
            chat, task = self.chat(db, chat_id, actor)
            draft = db.execute("SELECT * FROM drafts WHERE chat=? AND version=?", (chat_id, version)).fetchone()
            if not draft or not task:
                raise HTTPException(404, "Черновик не найден.")
            if body is None and draft["confirmed"]:
                return
            state, scope, docs, _, _ = self.reconcile(db, chat, task, actor, config(db))
            consent = d.active_consent(db, chat_id, actor, task, scope)
            if (not consent or consent["id"] != draft["consent"] or draft["stale"] or state == "checking"
                    or dumps(scope) != draft["scope"] or not task["result"]
                    or task["result"]["status"] != "eligible"
                    or not d.validated(task["result"], d.evidence_for(scope, d.load_private_terms(db, actor["id"], docs))[1])):
                error = "Основание черновика устарело. Проверьте договор заново."
            elif body is not None:
                d.add_draft(db, chat_id, task, consent["id"], body)
                self.save(db, chat_id, "draft", task)
                d.message(db, chat_id, "draft", "Изменения сохранены как новая версия.")
            else:
                db.execute("UPDATE drafts SET confirmed=unixepoch() WHERE id=? AND confirmed IS NULL", (draft["id"],))
                self.save(db, chat_id, "confirmed", task)
                d.message(db, chat_id, "draft", PRIVATE_TEXT["confirmed"] + f" Версия {version}.")
                record(db, uuid4().hex, "confirmation", state="confirmed", version=version)
        if error:
            raise HTTPException(409, error)


def redact(text, values):
    for value in sorted(set(values), key=len, reverse=True):
        text = re.sub(re.escape(value), "[скрыто]", text, flags=re.I)
    text = re.sub(r"\b[\w.+-]+@[\w.-]+\.\w+\b|(?<!\w)(?:\+7|8)[(\d -]{8,}\d", "[скрыто]", text)
    return text
