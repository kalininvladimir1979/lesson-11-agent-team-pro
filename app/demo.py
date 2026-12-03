from http.cookies import SimpleCookie
from urllib.parse import parse_qs

from starlette.datastructures import MutableHeaders

from .store import dumps

WORKSPACE_COOKIE = "lesson11_workspace"


def demo_enabled(store):
    with store.db() as db:
        row = db.execute("SELECT value FROM settings WHERE key='passwordless_demo'").fetchone()
        return row is not None and row["value"] == dumps(True)


class DemoDispatch:
    def __init__(self, app, store, demo_factory):
        self.app = app
        self.store = store
        self.demo_factory = demo_factory
        self.demo = None

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"].startswith("/static/"):
            await self.app(scope, receive, send)
            return
        headers = dict(scope["headers"])
        cookies = SimpleCookie()
        cookies.load(headers.get(b"cookie", b"").decode("latin-1"))
        workspace = cookies.get(WORKSPACE_COOKIE)
        private = workspace is not None and workspace.value == "private"
        switch = None
        if scope["method"] == "GET" and scope["path"] in {"/", "/dev", "/adminvk"}:
            query = parse_qs(scope["query_string"].decode("latin-1"))
            if query.get("normal") == ["1"]:
                private, switch = True, "private"
            elif query.get("demo") == ["1"]:
                private, switch = False, "demo"
        target = self.app
        if not private and demo_enabled(self.store):
            if self.demo is None:
                self.demo = self.demo_factory()
            target = self.demo

        async def with_cookie(message):
            if switch is not None and message["type"] == "http.response.start":
                security = "; Secure" if scope["scheme"] == "https" else ""
                MutableHeaders(scope=message).append(
                    "Set-Cookie", f"{WORKSPACE_COOKIE}={switch}; Path=/; HttpOnly; SameSite=Strict{security}")
            await send(message)

        await target(scope, receive, with_cookie)
