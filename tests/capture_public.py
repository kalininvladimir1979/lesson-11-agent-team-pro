"""Record the real serialized OpenAI request body using a test transport."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from .test_acceptance import MIXED, Scenario


def main():
    with TemporaryDirectory() as directory:
        scenario = Scenario(Path(directory))
        scenario.key()
        client, chat = scenario.new()
        view = scenario.send(client, chat, MIXED)
        assert len(scenario.public_requests) == 1 and not scenario.qwen_requests
        payload = scenario.public_requests[0]
        serialized = json.dumps(payload, ensure_ascii=False)
        forbidden = ("CTR-101", "Проверь мой договор", "Марина", chat.rsplit("/", 1)[1])
        assert all(value not in serialized for value in forbidden)
        result = {"transport": "httpx.MockTransport; исходящий запрос перехвачен до сети",
                  "synthetic_user_input": MIXED, "outbound_body": payload,
                  "public_calls": 1, "private_calls_before_consent": view["task"]["calls"], "state": view["state"],
                  "checks": {"contract_id_absent": True, "raw_mixed_text_absent": True,
                             "student_name_absent": True, "chat_id_absent": True}}
        Path("evidence/public-payload-test.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n")


if __name__ == "__main__":
    main()
