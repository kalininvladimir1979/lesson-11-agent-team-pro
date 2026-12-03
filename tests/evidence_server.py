"""Temporary HTTP app with a live local provider and synthetic accounts."""
import json
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory

import uvicorn

from app.main import create_app
from app.setup import ACCOUNTS, initialize


def main():
    with TemporaryDirectory() as path:
        app = create_app(Path(path) / "browser.sqlite")
        passwords = {login: secrets.token_urlsafe(18) for login, *_ in ACCOUNTS}
        initialize(app.state.store, passwords)
        fixture = Path(".local/browser-fixture.json")
        fixture.parent.mkdir(parents=True, exist_ok=True)
        fixture.write_text(json.dumps(passwords))
        fixture.chmod(0o600)
        try:
            uvicorn.run(app, host="127.0.0.1", port=8112, log_level="warning")
        finally:
            fixture.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
