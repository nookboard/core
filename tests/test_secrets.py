import http.server
import json
import threading
from pathlib import Path

import pytest
from conftest import add_plugin
from test_backends import SAY, add_backend, live, processes, pytestmark, until  # noqa: F401
from test_install import pack

from nookboard.vault import Vault

SECRET = "s3cret-한글-\"quoted\""
TOKEN = {"token": {"title": "Token", "required": True}}
COUNT = SAY + "say(names=sorted(start['secrets']), length=len(start['secrets'].get('token', '')))\nsys.stdin.read()\n"
PATH = "/api/admin/plugins/live/secrets/token"


def test_backend_logs_in_with_its_secret(live):  # noqa: F811
    seen = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append(self.headers["Authorization"])
            self.send_response(200 if seen[-1] == "Bearer good" else 401)
            self.end_headers()

        def log_message(self, *args):
            pass

    code = SAY + """
import urllib.error, urllib.request
headers = {"Authorization": "Bearer " + start["secrets"]["token"]}
try:
    with urllib.request.urlopen(urllib.request.Request(start["settings"]["url"], headers=headers)) as response:
        say(login=response.status)
except urllib.error.HTTPError as error:
    print(json.dumps({"type": "error", "message": f"HTTP {error.code}"}))
sys.stdin.read()
"""
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        url = f"http://127.0.0.1:{server.server_port}/"
        settings = {"type": "object", "properties": {"url": {"type": "string", "default": url}}}
        add_backend(live.board.plugins, "live", code, network=True, settings=settings, secrets=TOKEN)
        with live:
            assert live.backend().status == "setup" and "Token" in live.backend().error
            assert live.phone.put(PATH, json={"value": "bad"}).status_code == 204
            until(lambda: live.backend().error == "HTTP 401")
            assert live.phone.put(PATH, json={"value": "good"}).status_code == 204
            assert live.running() == {"login": 200}
        server.shutdown()
    assert seen == ["Bearer bad", "Bearer good"]


def test_secret_never_leaves_the_core_except_to_its_backend(live, caplog):  # noqa: F811
    caplog.set_level("DEBUG")
    add_backend(live.board.plugins, "live", COUNT, secrets=TOKEN)
    add_backend(live.board.plugins, "other", COUNT)
    with live:
        phone, display = live.phone, live.board.display
        saved = phone.put(PATH, json={"value": SECRET})
        assert live.running() == {"names": ["token"], "length": len(SECRET)}
        assert live.running("other") == {"names": [], "length": 0}
        live.save(loop=False)
        live.save(loop=True)  # Also fills the backup.
        state = phone.get("/api/admin/state")
        assert state.json()["secrets"] == {"live": ["token"]}
        preview = state.json()["preview"].replace("/display", "/backends")
        draft = {k: state.json()[k] for k in ("pages", "disabled", "plugin_settings")}
        texts = [
            saved.text, state.text, display.get("/api/display/state").text, phone.get(preview).text,
            phone.get("/api/admin/backends").text, phone.post("/api/admin/preview", json=draft).text,
            phone.get(PATH).text, repr(live.backend().launch), caplog.text,
        ]
        for name in ("config.json", "config.json.bak", "devices.json"):
            texts.append((live.board.path / name).read_text())
        for pid in processes(live.board.path):
            texts += [Path(f"/proc/{pid}/{name}").read_bytes().decode(errors="replace") for name in ("cmdline", "environ")]
        assert not [text for text in texts if "s3cret" in text]

    file = live.board.path / "secrets.json"
    assert json.loads(file.read_text()) == {"live": {"token": SECRET}}
    assert file.stat().st_mode & 0o777 == 0o600


def test_secret_survives_a_restart_and_can_be_deleted(live):  # noqa: F811
    add_backend(live.board.plugins, "live", COUNT, secrets=TOKEN)
    with live:
        live.phone.put(PATH, json={"value": "abc"})
        live.running()
    with live:
        assert live.running()["length"] == 3
        assert live.phone.delete(PATH).status_code == 204
        until(lambda: live.count() == 0)
        assert live.backend().status == "setup"
        assert live.phone.delete(PATH).status_code == 404
        assert live.admin()["secrets"] == {}


def test_update_keeps_secrets_and_removal_deletes_them(live, tmp_path):  # noqa: F811
    def upload(secrets):
        return live.phone.post("/api/admin/plugins", content=pack(
            tmp_path, "live", extra=[("backend/main.py", COUNT)], backend={"module": "main.py"}, secrets=secrets))

    with live:
        assert upload(TOKEN).status_code == 200
        live.phone.put(PATH, json={"value": "abc"})
        assert live.running()["names"] == ["token"]
        # A version that no longer asks for the secret does not get it.
        assert upload({}).status_code == 200
        until(lambda: live.backend().state == {"names": [], "length": 0})
        assert upload(TOKEN).status_code == 200
        until(lambda: live.backend().state == {"names": ["token"], "length": 3})
        live.phone.delete("/api/admin/plugins/live")
        assert "abc" not in (live.board.path / "secrets.json").read_text()


def test_only_paired_devices_may_change_declared_secrets(live):  # noqa: F811
    add_backend(live.board.plugins, "live", COUNT, secrets=TOKEN)
    with live:
        for client in (live.board.remote("192.168.0.77"), live.board.display):
            assert client.put(PATH, json={"value": "x"}).status_code == 401
            assert client.delete(PATH).status_code == 401
        for path in (PATH + "x", PATH.replace("live", "demo"), PATH.replace("live", "gone")):
            assert live.phone.put(path, json={"value": "x"}).status_code == 404
        assert live.phone.put(PATH, json={"value": ""}).status_code == 422
    assert not (live.board.path / "secrets.json").exists()


@pytest.mark.parametrize("change", [
    {"secrets": TOKEN},
    {"secrets": {"to/ken": {"title": "x"}}, "backend": {"module": "main.py"}},
    {"secrets": {"token": {}}, "backend": {"module": "main.py"}},
])
def test_unusable_secrets_are_refused(board, change):
    add_plugin(board.plugins, "bad", **change)
    (board.plugins / "bad" / "backend").mkdir()
    (board.plugins / "bad" / "backend" / "main.py").write_text("")
    board.start()
    assert "secret" in board.phone().get("/api/admin/state").json()["plugin_errors"]["bad"]


def test_damaged_file_is_not_quoted_in_the_log(tmp_path, caplog):
    (tmp_path / "secrets.json").write_text('{"live": {"token": ["s3cret"]}}')
    assert Vault(tmp_path / "secrets.json").names() == {}
    assert "ignored" in caplog.text and "s3cret" not in caplog.text
