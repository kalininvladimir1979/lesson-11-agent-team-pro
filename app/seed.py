from .store import insert_document

DEMO_DATE = "2026-12-15"
MARINA = "Марина Андреевна Лебедева"
ILYA = "Илья Сергеевич Соколов"
PUBLIC = {
    "1.1": "Программа «Практика ИИ» длится восемь недель. Материалы открываются по понедельникам.",
    "2.1": "В программу входят групповые занятия.",
    "3.2": "Индивидуальные консультации назначаются по условиям договора. Одно обращение соответствует одной консультации.",
    "4.1": "Записи групповых занятий доступны в течение тридцати дней.",
    "5.1": "Для практики нужен компьютер с браузером. Установка специального ПО для групповых занятий не требуется.",
    "6.1": "В конце курса учащийся демонстрирует учебный проект и получает обратную связь.",
}
BASE = {"4.1": "Индивидуальные консультации не входят."}
ADD = {
    "1": "Дополнение к договору CTR-101 подписано сторонами 25.11.2026. Учебный реестр ДП-101; место подписания — Москва.",
    "2": "Взамен пункта 4.1 договора предоставляются две индивидуальные консультации по 45 минут.",
    "3": "Дополнение действует с 1 декабря 2026 года по 31 января 2027 года включительно.",
}


def seed(db):
    ids = {r["login"]: r["id"] for r in db.execute("SELECT login,id FROM users")}
    rows = [
        ("PUB-01", "public", "Открытая карточка «Практика ИИ»", None, None, None, 0, None, None, PUBLIC, {}),
        ("CTR-101", "contract", "Договор CTR-101", ids["marina"], None, None, 1, None, None,
         {"1.1": f"Договор CTR-101 заключён с {MARINA}. Программа «Практика ИИ».", **BASE}, {"count": 0, "duration_minutes": 0}),
        ("ADD-101", "addendum", "Подписанное дополнение ADD-101", ids["marina"], "CTR-101", "4.1", 1, "2026-12-01", "2027-01-31", ADD,
         {"count": 2, "duration_minutes": 45}),
        ("CTR-102", "contract", "Договор CTR-102", ids["ilya"], None, None, 1, None, None,
         {"1.1": f"Договор CTR-102 заключён с {ILYA}. Программа «Практика ИИ».", **BASE}, {"count": 0, "duration_minutes": 0}),
    ]
    for code, kind, title, owner, related, replaces, signed, starts, ends, clauses, facts in rows:
        insert_document(db, code=code, version=1, kind=kind, title=title, owner=owner, program="AI-PRACTICE",
                        related=related, replaces=replaces, signed=signed, starts=starts, ends=ends, active=1,
                        clauses=clauses, facts=facts)
