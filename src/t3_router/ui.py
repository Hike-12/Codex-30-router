"""A single-user loopback panel. All routing decisions stay in Router."""

import json
import secrets
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from typing import Any

from pydantic import Field, ValidationError

from . import RouterError
from .doctor import diagnose
from .links import link_status, set_links
from .router import Router
from .rules import Complexity, Family, InstanceId, Name, PromptOverride
from .storage import Document

MAX_BODY = 256 * 1024


class Preview(Document):
    complexity: Complexity
    task_tags: list[Name] = Field(default_factory=list, max_length=100)
    only_families: list[Family] | None = None
    prompt_override: PromptOverride | None = None


class Clear(Document):
    instance_id: InstanceId


class LinkRequest(Document):
    enabled: bool


class Panel(ThreadingHTTPServer):
    def __init__(self, router: Router, port: int = 0):
        self.router = router
        self.token = secrets.token_urlsafe(32)
        self.nonce = secrets.token_urlsafe(24)
        template = files("t3_router").joinpath("panel.html").read_text(encoding="utf-8")
        self.page = template.replace("__TOKEN__", self.token).replace("__NONCE__", self.nonce)
        super().__init__(("127.0.0.1", port), Handler)
        self.host = f"127.0.0.1:{self.server_port}"
        self.origin = f"http://{self.host}"


class Handler(BaseHTTPRequestHandler):
    server: Panel
    timeout = 8

    def log_message(self, format: str, *args: Any) -> None:
        # URLs, request headers and bodies never belong in the console.
        pass

    def reply(self, code: int, body: str, mime: str = "application/json") -> None:
        data = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", f"{mime}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        self.send_header("X-Frame-Options", "DENY")
        nonce = self.server.nonce
        self.send_header(
            "Content-Security-Policy",
            f"default-src 'none'; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'; "
            "connect-src 'self'; img-src data:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(data)

    def error(self, code: int, message: str) -> None:
        self.reply(code, json.dumps({"error": message}))

    def send_error(self, code: int, message: str | None = None, explain: str | None = None) -> None:
        self.error(405 if code == 501 else code, "Unsupported request")

    def _request(self) -> None:
        server = self.server
        if self.headers.get_all("Host") != [server.host]:
            return self.error(403, "Invalid host")
        origins = self.headers.get_all("Origin", [])
        write = self.command != "GET"
        if (origins or write) and origins != [server.origin]:
            return self.error(403, "Invalid origin")
        if self.headers.get("Sec-Fetch-Site") in {"cross-site", "same-site"}:
            return self.error(403, "Cross-origin request")
        if self.path == "/" and not write:
            return self.reply(200, server.page, "text/html")
        tokens = self.headers.get_all("X-Router-Token", [])
        if (
            len(tokens) != 1
            or not tokens[0].isascii()
            or not secrets.compare_digest(tokens[0], server.token)
        ):
            return self.error(403, "Reload this panel to start a new session.")
        body = {}
        if write:
            if (
                self.headers.get_content_type() != "application/json"
                or len(self.headers.get_all("Content-Type", [])) != 1
            ):
                return self.error(415, "Expected application/json")
            lengths = self.headers.get_all("Content-Length", [])
            if (
                "Transfer-Encoding" in self.headers
                or len(lengths) != 1
                or not lengths[0].isascii()
                or not lengths[0].isdigit()
            ):
                return self.error(400, "Expected a single content length")
            if len(lengths[0]) > 8 or int(lengths[0]) > MAX_BODY:
                return self.error(413, "Request too large")
            raw = self.rfile.read(int(lengths[0]))
            if len(raw) != int(lengths[0]):
                return self.error(400, "Incomplete body")
            body = json.loads(raw.decode("utf-8"))
            if not isinstance(body, dict):
                return self.error(400, "Expected a JSON object")
        router = server.router
        match self.command, self.path:
            case "GET", "/api/status":
                result = router.get_quota_status().model_dump_json()
            case "GET", "/api/catalog":
                result = json.dumps([entry.model_dump() for entry in router.catalog()])
            case "GET", "/api/rules":
                result = router.get_rules().model_dump_json()
            case "GET", "/api/links":
                result = link_status(router.paths.router).model_dump_json()
            case "POST", "/api/links":
                set_links(router.paths.router, LinkRequest.model_validate(body).enabled)
                result = link_status(router.paths.router).model_dump_json()
            case "GET", "/api/doctor":
                result = diagnose(router).model_dump_json()
            case "GET", "/api/setup":
                from .server import mcp_config

                result = json.dumps(mcp_config(router))
            case (("POST" | "PATCH"), "/api/rules"):
                result = router.update_rules(body).model_dump_json()
            case "POST", "/api/preview":
                query = Preview.model_validate(body)
                result = router.preview_route(
                    query.complexity,
                    query.task_tags,
                    query.only_families,
                    prompt_override=query.prompt_override,
                ).model_dump_json()
            case "POST", "/api/clear-cooldown":
                router.clear_cooldown(Clear.model_validate(body).instance_id)
                result = '{"ok":true}'
            case _:
                return self.error(404, "Unknown endpoint")
        self.reply(200, result)

    def do_GET(self) -> None:
        try:
            self._request()
        except (ConnectionError, TimeoutError):
            return
        except RouterError as exc:
            self.error(422, str(exc))
        except (ValidationError, ValueError, RecursionError):
            self.error(400, "Invalid JSON or request fields.")

    do_POST = do_PATCH = do_GET


def serve_ui(router: Router, port: int, no_open: bool) -> None:
    try:
        with Panel(router, port) as server:
            print(f"t3-router  {server.origin}/   Press Ctrl+C to stop.", flush=True)
            if not no_open:
                webbrowser.open(server.origin + "/")
            server.serve_forever()
    except KeyboardInterrupt:
        return
    except (OSError, OverflowError):
        raise RouterError(
            "Cannot start the loopback UI. Check the installation and port."
        ) from None
