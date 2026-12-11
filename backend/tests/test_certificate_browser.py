"""Real browser renders explicit offline API fixtures; no credentials or devices."""

import json
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Thread

from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[2]


def test_renewal_states_browser():
    browser_path = Path("C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe")
    assert browser_path.exists(), "offline browser executable missing"

    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(
        ("127.0.0.1", 0), partial(Handler, directory=str(ROOT / "frontend/dist"))
    )
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    out = ROOT.parent / "evidence/ui-offline-only"
    out.mkdir(exist_ok=True)
    origin = f"http://127.0.0.1:{server.server_port}"
    project = dict(
        id="fixture-project", name="离线界面夹具 · 非实时设备", token="", archived=False
    )
    renewal = dict(
        state="automatic",
        generation=2,
        trust_generation=1,
        next_check="2026-12-11T20:00:00+08:00",
        last_success="2026-12-11T08:00:00+08:00",
    )
    credential = dict(
        id="fixture-credential",
        name="临时展示凭据",
        fingerprint="a" * 64,
        expires_at="2027-03-10T08:00:00+08:00",
        renewal=renewal,
    )
    connection = dict(
        id="fixture-connection",
        target_id="fixture-target",
        name="离线展示：模型对象（无设备连接）",
        adapter="xiyue.model",
        mode="model",
        config=dict(
            base_url="https://127.0.0.1:1/eval/v2",
            environment="offline-ui-fixture",
            revision="fixture-only",
        ),
        credential_id=credential["id"],
        credential=credential,
        enabled=True,
        state="verified",
        message="仅用于离线界面测试，不是实际设备连接状态。",
        verified=None,
        checked_at=None,
    )

    def api(route):
        path = route.request.url.split("/api/v1", 1)[1]
        if path == "/browser-session":
            data = dict(projects=[project], selected=project["id"])
        elif path.endswith("/connections"):
            data = [connection]
        elif path.endswith("/connection-adapters"):
            data = [
                dict(
                    id="xiyue.model",
                    name="独立模型",
                    mode="model",
                    source="real",
                    authentication="mtls",
                )
            ]
        elif path.endswith("/connection-credentials"):
            data = [credential]
        else:
            data = []
        assert route.request.method == "GET", (
            "offline UI test must not submit mutations"
        )
        route.fulfill(
            status=200,
            content_type="application/json",
            body=json.dumps({"data": data, "error": None}),
        )

    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch(executable_path=str(browser_path))
            page = browser.new_page(
                viewport={"width": 1440, "height": 1000}, locale="zh-CN"
            )
            errors = []
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.route("**/api/v1/**", api)
            page.goto(origin + "/#connections")
            expect(
                page.get_by_text("自动续期已启用", exact=False).first
            ).to_be_visible()
            expect(
                page.get_by_role("button", name="验证连接", exact=True)
            ).to_be_enabled()
            page.screenshot(path=str(out / "01-自动续期-离线界面.png"), full_page=True)
            for state, text in [
                ("needs_attention", "自动续期遇到问题"),
                ("expired", "凭据已过期"),
                ("revoked", "授权已撤销"),
                ("unavailable", "凭据库不可用"),
            ]:
                renewal["state"] = state
                page.reload()
                expect(page.get_by_text(text, exact=False).first).to_be_visible()
                if state != "needs_attention":
                    expect(
                        page.get_by_role("button", name="验证连接", exact=True)
                    ).to_be_disabled()
            page.screenshot(
                path=str(out / "02-凭据不可用-离线界面.png"), full_page=True
            )
            assert not errors
            browser.close()
    finally:
        server.shutdown()
        server.server_close()
        thread.join()
