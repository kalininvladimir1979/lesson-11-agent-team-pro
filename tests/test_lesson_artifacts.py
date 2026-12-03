import json

import httpx

from tests.lesson_stand import lite_run, make_stand, outage_run, pro_run
from tests.live_openai_evidence import Capture, check_access, run_cases


def test_isolated_stands_reproduce_lite_and_pro(tmp_path):
    lite, captured = make_stand(tmp_path / "lite", "lite")
    assert len(lite_run(lite, captured)) == 4
    pro, _ = make_stand(tmp_path / "pro", "pro")
    assert len(pro_run(pro)) == 5
    offline, _ = make_stand(tmp_path / "off", "pro", unavailable=True)
    assert outage_run(offline)["after"]["state"] == "error"


def test_live_collector_records_two_chat_cases_and_six_alternating_requests(tmp_path):
    def interception(request):
        if request.method == "GET":
            return httpx.Response(200, json={"id": "gpt-4.1-mini"})
        payload = json.loads(request.content)
        data = json.loads(payload["messages"][1]["content"])
        refs = [f"{ref['source_id']}@{ref['version']}#{ref['clause_id']}"
                for ref in data["published_clauses"] if ref["clause_id"] in {"2.1", "3.2"}]
        result = {
            "answer": "Групповые занятия входят в программу. Индивидуальные консультации зависят от договора.",
            "references": refs,
        }
        return httpx.Response(200, json={"model": "gpt-4.1-mini", "choices": [{"message": {"content": json.dumps(result)}}]})

    provider = Capture(httpx.MockTransport(interception))
    assert check_access(provider, "test-key", "gpt-4.1-mini")["state"] == "ready"
    result = run_cases(tmp_path, provider, "test-key", "gpt-4.1-mini")
    assert result == {"public_cases": 2, "comparison_cases": 6, "verified_cases": 6}
    assert len(provider.bodies) == 8
    a_b = json.loads((tmp_path / "gpt-context-ab-real.json").read_text())
    assert {row["context_chars"] for row in a_b["rows"] if row["variant"] == "A"}.isdisjoint(
        row["context_chars"] for row in a_b["rows"] if row["variant"] == "B"
    )
    assert "test-key" not in (tmp_path / "gpt-public-cases-real.json").read_text()


def test_only_the_official_openai_request_uses_the_configured_local_proxy(monkeypatch):
    from app.providers import LOCAL, OPENAI, Providers

    seen = []
    monkeypatch.setenv("LESSON_OPENAI_PROXY", "http://127.0.0.1:1084")

    class FakeClient:
        def __init__(self, **options):
            seen.append(options)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def request(self, method, url, **kwargs):
            return httpx.Response(200, request=httpx.Request(method, url), json={})

    monkeypatch.setattr(httpx, "Client", FakeClient)
    client = Providers()
    assert client.call("GET", OPENAI + "/models", 1)[1]["channel"] == "local_proxy"
    client.call("GET", LOCAL + "/api/version", 1)
    assert seen[0]["proxy"] == "http://127.0.0.1:1084"
    assert seen[1]["proxy"] is None
    assert all(not call["trust_env"] and not call["follow_redirects"] for call in seen)
