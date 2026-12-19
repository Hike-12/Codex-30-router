import json
import threading
from http.client import HTTPConnection
from pathlib import Path

import pytest
from conftest import NOW, cache, settings, window

from t3_router.router import Router
from t3_router.ui import MAX_BODY, Panel


@pytest.fixture
def panel(paths):
    settings(paths, a="claudeAgent", b="claudeAgent")
    cache(paths, "a", window("session", 65), auth={"token": "private-fixture"})
    cache(paths, "b", window("session", 45))
    router = Router(paths, NOW.timestamp)
    with Panel(router) as server:
        worker = threading.Thread(target=server.serve_forever, args=(0.02,))
        worker.start()
        try:
            yield server
        finally:
            server.shutdown()
            worker.join(timeout=5)


def request(panel, path, method="GET", body=None, **headers):
    conn = HTTPConnection("127.0.0.1", panel.server_port, timeout=30)
    try:
        conn.request(method, path, body, headers)
        response = conn.getresponse()
        data = response.read().decode()
        assert "Access-Control-Allow-Origin" not in response.headers
        assert response.headers["Cache-Control"] == "no-store"
        assert "private-fixture" not in data
        if path != "/" or response.status != 200:
            assert panel.token not in data
        return response.status, data, response.headers
    finally:
        conn.close()


def post(panel, path, body, method="POST", **changes):
    headers = {
        "X-Router-Token": panel.token,
        "Origin": panel.origin,
        "Content-Type": "application/json",
    }
    headers.update(changes)
    return request(panel, path, method, body, **headers)[0]


def test_loopback_bootstrap_and_read_endpoints(panel, paths):
    assert panel.server_address[0] == "127.0.0.1"
    code, page, headers = request(panel, "/")
    assert code == 200 and panel.token in page and panel.token not in panel.origin
    assert "frame-ancestors 'none'" in headers["Content-Security-Policy"]
    assert "script-src 'nonce-" in headers["Content-Security-Policy"]
    assert "<script src" not in page and "https://" not in page
    with Panel(panel.router) as second:
        assert second.token != panel.token

    def get(endpoint):
        status, body, _ = request(panel, "/api/" + endpoint, **{"X-Router-Token": panel.token})
        assert status == 200
        return json.loads(body)

    assert get("status")["top_picks"]["high"]["providerInstanceId"] == "a"
    assert get("rules")["weights"]["five_hour"] == 0.6
    assert get("doctor")["errors"] == 0
    setup = get("setup")["mcpServers"]["t3-router"]
    assert Path(setup["command"]).is_absolute() and setup["args"][-1] == "serve"
    assert not paths.router.exists()


def test_host_origin_and_token_required(panel, paths):
    for path in ["/", "/api/status"]:
        for headers in (
            {"Host": "localhost"},
            {"Origin": "https://example.org"},
            {"Sec-Fetch-Site": "cross-site"},
        ):
            assert request(panel, path, **{"X-Router-Token": panel.token, **headers})[0] == 403
    assert request(panel, "/api/rules")[0] == 403
    body = '{"allowed_families":["codex"]}'
    for headers in [
        {"Origin": "null"},
        {"Origin": "http://127.0.0.1:1"},
        {"Host": "example.org"},
        {"X-Router-Token": "invalid"},
    ]:
        assert post(panel, "/api/rules", body, **headers) == 403
    assert request(panel, "/api/rules", "POST", body, **{"X-Router-Token": panel.token})[0] == 403
    assert request(panel, "/api/rules", "PATCH", body, Origin=panel.origin)[0] == 403
    assert request(panel, "/api/rules", "OPTIONS")[0] == 405
    assert not paths.router.exists()


def test_validated_updates_and_rejected_inputs(panel, paths):
    path = "/api/rules"
    assert post(panel, path, '{"weights":{"five_hour":0.7}}', "PATCH") == 200
    assert post(panel, path, '{"allowed_families":["claude"]}') == 200
    assert panel.router.get_rules().weights.five_hour == 0.7
    before = (paths.router / "rules.json").read_bytes()
    assert post(panel, path, '{"reserve_floor_pct":{"weekly":101}}') == 422
    assert post(panel, path, "{}", "POST", **{"Content-Type": "text/plain"}) == 415
    assert post(panel, path, "{}", **{"Content-Length": str(MAX_BODY + 1)}) == 413
    for raw in ("[]", "{", "null", b"\xff"):
        assert post(panel, path, raw) == 400
    assert post(panel, "/api/preview", '{"complexity":"invalid"}') == 400
    assert post(panel, "/api/preview", '{"complexity":"low","reserve":true}') == 400
    assert post(panel, "/api/bogus", "{}") == 404
    assert (paths.router / "rules.json").read_bytes() == before


def test_preview_and_clear_cooldown_are_separate_from_dispatch(panel, paths):
    router = panel.router
    router.report_rate_limit("a", 90)
    router.report_rate_limit("b", 45)
    assert post(panel, "/api/clear-cooldown", '{"instance_id":"../bad"}') == 400
    assert post(panel, "/api/clear-cooldown", '{"instance_id":"bogus"}') == 422
    assert post(panel, "/api/clear-cooldown", '{"instance_id":"a"}') == 200
    a, b = router.get_quota_status().instances
    assert a.cooldown_seconds == 0 and b.cooldown_seconds == 45
    assert a.recent_dispatch_count == 1
    state = paths.router / "state.json"
    before = state.read_bytes()
    status, body, _ = request(
        panel,
        "/api/preview",
        "POST",
        '{"complexity":"high","task_tags":["audit"],"only_families":["claude"]}',
        **{
            "X-Router-Token": panel.token,
            "Content-Type": "application/json",
            "Origin": panel.origin,
        },
    )
    assert (
        status == 200
        and json.loads(body) == router.preview_route("high", ["audit"], ["claude"]).model_dump()
    )
    assert state.read_bytes() == before


def test_ui_catalog_exposes_only_model_ids_and_reasoning(panel, paths):
    cache(
        paths,
        "a",
        models=[
            {
                "slug": "sonnet",
                "private": "private-fixture",
                "capabilities": {
                    "optionDescriptors": [
                        {"id": "effort", "options": [{"id": "medium"}]},
                        {"id": "mode", "options": [{"id": "private-fixture"}]},
                    ]
                },
            }
        ],
        auth={"token": "private-fixture"},
    )
    headers = {"X-Router-Token": panel.token}
    code, body, _ = request(panel, "/api/catalog", **headers)
    assert code == 200
    assert json.loads(body) == [
        {
            "instance_id": "a",
            "display_name": None,
            "family": "claude",
            "models": {"sonnet": ["medium"]},
            "automatic_model": "sonnet",
        },
        {
            "instance_id": "b",
            "display_name": None,
            "family": "claude",
            "models": {},
            "automatic_model": None,
        },
    ]
    assert request(panel, "/api/catalog")[0] == 403


def test_ui_exposes_display_name_without_private_fields(panel, paths):
    cache(
        paths,
        "a",
        window("session", 65),
        displayName="Work  Claude\nPrimary",
        auth={"token": "private-fixture"},
    )
    headers = {"X-Router-Token": panel.token}
    code, status_body, _ = request(panel, "/api/status", **headers)
    assert code == 200
    status = json.loads(status_body)
    assert status["top_picks"]["high"]["display_name"] == "Work Claude Primary"
    assert status["instances"][0]["display_name"] == "Work Claude Primary"
    code, catalog_body, _ = request(panel, "/api/catalog", **headers)
    assert code == 200
    assert json.loads(catalog_body)[0]["display_name"] == "Work Claude Primary"


def test_links_require_session_and_reversible_change(panel, paths):
    agent = Path.home() / ".codex" / "AGENTS.md"
    agent.parent.mkdir()
    private = b"private-fixture\r\n"
    agent.write_bytes(private)
    assert request(panel, "/api/links")[0] == 403
    payload = '{"enabled":true}'
    assert post(panel, "/api/links", payload, Origin="https://other.invalid") == 403
    assert post(panel, "/api/links", payload, **{"X-Router-Token": "bogus"}) == 403
    assert post(panel, "/api/links", '{"enabled":true,"path":"other"}') == 400
    assert post(panel, "/api/links", '{"enabled":1}') == 400
    assert agent.read_bytes() == private and not paths.router.exists()
    assert post(panel, "/api/links", payload) == 200
    assert b"t3-router:start" in agent.read_bytes()
    assert (paths.router / "T3_ROUTER_RULES.md").is_file()
    _, body, _ = request(panel, "/api/links", **{"X-Router-Token": panel.token})
    assert json.loads(body)["files"]["~/.codex/AGENTS.md"] == "linked"
    assert post(panel, "/api/links", '{"enabled":false}') == 200
    assert agent.read_bytes() == private
    assert len(list(agent.parent.glob("*.bak-*"))) == 2


def test_ui_prompt_preview_uses_saved_locks_and_never_reserves(panel, paths):
    cache(paths, "a", models=[{"slug": "sonnet"}, {"slug": "opus"}])
    patch = {"locked_executors": {"medium": {"family": "claude", "model": "sonnet"}}}
    assert post(panel, "/api/rules", json.dumps(patch)) == 200
    guide = paths.router / "T3_ROUTER_RULES.md"
    assert "sonnet" in guide.read_text(encoding="utf8")
    params = {
        "complexity": "medium",
        "prompt_override": {"family": "claude", "instance_id": "a", "model": "opus"},
    }
    code, body, _ = request(
        panel,
        "/api/preview",
        "POST",
        json.dumps(params),
        **{
            "X-Router-Token": panel.token,
            "Origin": panel.origin,
            "Content-Type": "application/json",
        },
    )
    assert code == 200
    assert json.loads(body)["target"] == {"providerInstanceId": "a", "model": "opus"}
    assert not (paths.router / "state.json").exists()
    assert panel.router.get_rules().locked_executors["medium"].model == "sonnet"
    assert (
        post(
            panel, "/api/preview", '{"complexity":"low","prompt_override":{"instance_id":"../bad"}}'
        )
        == 400
    )
