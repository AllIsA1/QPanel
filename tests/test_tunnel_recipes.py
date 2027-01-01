"""Regression tests for panel/agent agreement and real tunnel data paths.

Set QPANEL_TEST_XRAY and/or QPANEL_TEST_HYSTERIA to executable paths to run
the corresponding loopback integration tests; without binaries they are skipped.
"""
from __future__ import annotations

import base64
import contextlib
import http.server
import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock
from urllib.parse import parse_qs, unquote, urlsplit

from agent import agent, recipes
from app import core, protocols


CTX = protocols.Ctx("11111111-2222-4333-8444-555555555555", 1, b"test-secret", "test")
ALLOWED = [{"user_id": CTX.user_uuid, "cred": CTX.cred("hysteria2")}]


def free_port(kind=socket.SOCK_STREAM):
    with socket.socket(socket.AF_INET, kind) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class QuietHandler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = b"qpanel tunnel works"
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


@contextlib.contextmanager
def destination():
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), QuietHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield httpd.server_address[1]
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join()


@contextlib.contextmanager
def running(command, log):
    with open(log, "w+", encoding="utf-8") as f:
        proc = subprocess.Popen(command, stdout=f, stderr=subprocess.STDOUT)
        try:
            proc.log_path = log
            yield proc
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)


def check_http(test, proxy_port, target_port, *processes):
    result = None
    for _ in range(8):
        result = subprocess.run(
            ["curl", "--silent", "--show-error", "--max-time", "2", "--noproxy", "",
             "--proxy", f"socks5h://127.0.0.1:{proxy_port}", f"http://127.0.0.1:{target_port}/"],
            capture_output=True, text=True,
        )
        if result.returncode == 0:
            break
        if any(p.poll() is not None for p in processes):
            break
        time.sleep(0.1)
    logs = "\n".join(Path(p.log_path).read_text() for p in processes)
    test.assertEqual(result.returncode, 0, result.stderr + "\n" + logs)
    test.assertEqual(result.stdout, "qpanel tunnel works")


class TunnelRecipeTests(unittest.TestCase):
    def test_agent_passes_allowed_to_recipes(self):
        received = {}

        class Recipe:
            def files(self, node, p):
                return {}

            def prepare(self, a, node, p):
                received.update(node)

            def validate(self, a, node, p):
                pass

        state = {"node": {"id": 1}, "allowed": ALLOWED}
        agent.Agent(None, None, None).configure(state, Recipe(), None)
        self.assertEqual(received["allowed"], ALLOWED)
        self.assertNotIn("allowed", state["node"])

    def test_agent_upgrade_restarts_changed_config_without_unit_change(self):
        state = {"node": {"id": 1, "protocol": "vless", "version": 2}, "allowed": ALLOWED,
                 "desired": "running", "deploy": True, "cmd": None}
        local = {"done_seq": 0, "installed": True, "version": 2, "agent_ver": "41"}
        commands = []

        class FakeRecipe:
            def facts(self, a, node, p):
                return {}

        with tempfile.TemporaryDirectory(prefix="qpanel-agent-", dir="/tmp/opencode") as td:
            a = agent.Agent(lambda path: state, lambda path, report: None, None,
                            sh=lambda cmd, **kwargs: (commands.append(cmd) or (0, "")), root=td)
            path = f"{a.paths(state['node']).etc}/xray.json"
            a.write(path, "old")
            with mock.patch.dict(agent.RECIPES, {"vless": FakeRecipe()}), \
                 mock.patch.object(a, "local", return_value=local), \
                 mock.patch.object(a, "stats", return_value={}), \
                 mock.patch.object(a, "unit_text", return_value="unchanged"), \
                 mock.patch.object(a, "reapply", side_effect=lambda st, rec: a.write(path, "new")), \
                 mock.patch.object(a, "service_state", return_value="running"):
                a.tick()
            self.assertIn(["systemctl", "restart", "qp-node-1"], commands)
            self.assertEqual(local["agent_ver"], agent.VERSION)

    def test_hysteria_sync_changes_and_revokes_users(self):
        rec = recipes.RECIPES["hysteria2"]
        with tempfile.TemporaryDirectory(prefix="qpanel-sync-", dir="/tmp/opencode") as td:
            a = agent.Agent(None, None, None)
            p = recipes.Paths(td, td, td, td, td)
            node = {"id": 1, "host": "127.0.0.1", "port": 443, "params": {}}
            commands = []
            original_sh = a.sh
            a.sh = lambda cmd, **kwargs: ((commands.append(cmd) or (0, "")) if cmd[0] in ("chown", "systemctl") else original_sh(cmd, **kwargs))
            rec.config(a, node, p, ALLOWED)
            rec.sync_users(a, node, p, ALLOWED, {})
            self.assertEqual(commands, [])
            rec.sync_users(a, node, p, [], {})
            self.assertEqual(commands[-1], ["systemctl", "restart", "qp-node-1"])
            self.assertNotIn(CTX.cred("hysteria2"), Path(td, "config.yml").read_text())
            rec.sync_users(a, node, p, ALLOWED, {})
            self.assertIn(CTX.cred("hysteria2"), Path(td, "config.yml").read_text())

    def test_panel_state_to_agent_and_subscription(self):
        db = core.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("INSERT INTO nodes(id,name,protocol,host,port,params,facts,created_at) VALUES(1,?,?,?,?,?,?,?)",
                   ("test", "hysteria2", "127.0.0.1", 443, "{}", '{"password":"stale"}', "2027-01-01"))
        db.execute("INSERT INTO group_nodes(group_code,node_id) VALUES('vpn',1)")
        user = core.create_user(db, core.Op("test"), group="vpn", expires_at="")["user"]
        user = dict(db.execute("SELECT * FROM users WHERE id=?", (user["id"],)).fetchone())
        with mock.patch.object(core, "list_artifacts", return_value=[]):
            state = core.node_state(db, CTX.secret, 1)
        with tempfile.TemporaryDirectory(prefix="qpanel-state-", dir="/tmp/opencode") as td:
            a = agent.Agent(None, None, None)
            p = recipes.Paths(td, td, td, td, td)
            a.configure(state, recipes.RECIPES["hysteria2"], p)
            config = Path(td, "config.yml").read_text()
            user_cred = protocols.Ctx(user["id"], user["cred_epoch"], CTX.secret, "").cred("hysteria2")
            self.assertIn(json.dumps(user["id"]) + ": " + json.dumps(user_cred), config)
            node = core.user_nodes(db, user)[0]
            link = protocols.build(node, protocols.Ctx(user["id"], user["cred_epoch"], CTX.secret, ""))
            self.assertEqual(urlsplit(link).username, user["id"])
            self.assertEqual(urlsplit(link).password, user_cred)

    def test_stale_hysteria_facts_do_not_override_credentials(self):
        db = core.connect(":memory:")
        self.addCleanup(db.close)
        db.execute("INSERT INTO nodes(id,name,protocol,host,port,params,facts,created_at) VALUES(1,?,?,?,?,?,?,?)",
                   ("test", "hysteria2", "127.0.0.1", 443, json.dumps({"obfs_password": "correct"}),
                    json.dumps({"password": "stale", "obfs_password": "stale", "pin_sha256": base64.b64encode(b"x" * 32).decode()}), "2027-01-01"))
        db.execute("INSERT INTO group_nodes(group_code,node_id) VALUES('g',1)")
        with mock.patch("app.extra.squad_nodes", return_value=[]), mock.patch("app.extra.expand_nodes", side_effect=lambda db, n: n):
            node = core.user_nodes(db, {"id": CTX.user_uuid, "group_code": "g"})[0]
        uri = urlsplit(protocols.build(node, CTX))
        self.assertEqual(uri.username, CTX.user_uuid)
        self.assertEqual(uri.password, CTX.cred("hysteria2"))
        query = parse_qs(uri.query)
        self.assertEqual(query["pinSHA256"], [(b"x" * 32).hex()])
        self.assertEqual(query["insecure"], ["1"])
        self.assertEqual(node["params"]["obfs_password"], "correct")

    @unittest.skipUnless(os.environ.get("QPANEL_TEST_HYSTERIA"), "set QPANEL_TEST_HYSTERIA")
    def test_real_hysteria_client_to_http_site(self):
        binary = os.environ["QPANEL_TEST_HYSTERIA"]
        with tempfile.TemporaryDirectory(prefix="qpanel-hy-", dir="/tmp/opencode") as td, destination() as target_port:
            p = recipes.Paths(td, td, td, td, td)
            a = agent.Agent(None, None, None)
            node = {"id": 1, "name": "test", "host": "127.0.0.1", "port": free_port(socket.SOCK_DGRAM), "params": {}}
            rec = recipes.RECIPES["hysteria2"]
            rec.config(a, node, p, ALLOWED)
            facts = rec.facts(a, node, p)
            link = protocols.build({**node, "protocol": "hysteria2", "params": {**node["params"], **facts}}, CTX)
            proxy_port = free_port()
            client_config = Path(td, "client.json")
            client_config.write_text(json.dumps({"server": link, "socks5": {"listen": f"127.0.0.1:{proxy_port}"}}))
            with running([binary, "server", "-c", f"{td}/config.yml"], f"{td}/server.log") as server:
                with running([binary, "client", "-c", str(client_config)], f"{td}/client.log") as client:
                    check_http(self, proxy_port, target_port, server, client)

    @unittest.skipUnless(os.environ.get("QPANEL_TEST_XRAY"), "set QPANEL_TEST_XRAY")
    def test_real_vless_reality_client_to_http_site(self):
        binary = os.environ["QPANEL_TEST_XRAY"]
        with tempfile.TemporaryDirectory(prefix="qpanel-xray-", dir="/tmp/opencode") as td, destination() as target_port:
            os.symlink(binary, f"{td}/xray")
            p = recipes.Paths(td, td, td, td, td)
            a = agent.Agent(None, None, None)
            rec = recipes.RECIPES["vless"]
            node = {"id": 1, "name": "test", "host": "127.0.0.1", "port": free_port(), "params": {}}
            # Use panel-supplied keypair: this path previously rotated the SID
            # every time the agent synchronized users.
            keys = rec._reality(a, node, p)
            node["params"] = {"priv": keys["private"], "pbk": keys["public"]}
            rec.config(a, node, p, ALLOWED)
            facts = rec.facts(a, node, p)
            link = protocols.build({**node, "protocol": "vless", "params": {**node["params"], **facts}}, CTX)
            uri, q = urlsplit(link), parse_qs(urlsplit(link).query)
            # Recent Xray protects private destinations by default. Allow just
            # this loopback HTTP target for the test; production keeps the guard.
            server_path = Path(td, "xray.json")
            server_config = json.loads(server_path.read_text())
            server_config["outbounds"][0]["settings"] = {"firewall": [{"action": "allow", "ip": ["127.0.0.1/32"], "port": target_port}]}
            server_path.write_text(json.dumps(server_config))
            proxy_port = free_port()
            client_config = {
                "log": {"loglevel": "warning"},
                "inbounds": [{"listen": "127.0.0.1", "port": proxy_port, "protocol": "socks", "settings": {"udp": True}}],
                "outbounds": [{"protocol": "vless", "settings": {"address": uri.hostname, "port": uri.port,
                    "id": unquote(uri.username), "encryption": "none", "flow": q["flow"][0]},
                    "streamSettings": {"network": "tcp", "security": "reality", "realitySettings": {
                        "serverName": q["sni"][0], "fingerprint": q["fp"][0], "password": q["pbk"][0], "shortId": q["sid"][0]}}}],
            }
            client_path = Path(td, "client.json")
            client_path.write_text(json.dumps(client_config))
            with running([binary, "run", "-c", f"{td}/xray.json"], f"{td}/server.log") as server:
                with running([binary, "run", "-c", str(client_path)], f"{td}/client.log") as client:
                    check_http(self, proxy_port, target_port, server, client)
