"""Unit tests for all 19 panel protocols, form validation, share-link importer, and preview."""

from __future__ import annotations

import base64
import json
import sys
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

PANEL_DIR = Path(__file__).resolve().parent.parent
if str(PANEL_DIR) not in sys.path:
    sys.path.insert(0, str(PANEL_DIR))

from app import protocols


def _ctx(seq: int = 0) -> protocols.Ctx:
    return protocols.Ctx(
        user_uuid="11111111-2222-4333-8444-555555555555",
        epoch=1,
        secret=b"test-panel-secret-bytes-1234567890",
        label="YP",
        seq=seq,
    )


def _node(protocol: str, host: str = "vpn.example.com", port: int = 443, name: str = "Node1", **params) -> dict:
    return {"id": 1, "name": name, "protocol": protocol, "host": host, "port": port, "params": params}


class TestProtocolsAll19(unittest.TestCase):
    def test_vless_xhttp_reality_and_encryption(self):
        n = {
            "id": 1,
            "name": "Node1",
            "protocol": "vless",
            "host": "vpn.example.com",
            "port": 443,
            "params": {
                "type": "xhttp",
                "security": "reality",
                "encryption": "mlkem768x25519plus.native",
                "sni": "www.microsoft.com",
                "fp": "chrome",
                "pbk": "PUBKEY123",
                "sid": "abcd",
                "spx": "/x",
                "path": "/api",
                "host": "cdn.example.com",
                "xhttp_mode": "packet-up",
                "extra": '{"scMaxEachPostBytes":100000}',
            },
        }
        link = protocols.build(n, _ctx())
        self.assertTrue(link.startswith(f"vless://{protocols._vless_uuid(_ctx())}@vpn.example.com:443?"), msg=link)
        q = parse_qs(urlsplit(link).query)
        self.assertEqual(q["type"], ["xhttp"])
        self.assertEqual(q["security"], ["reality"])
        self.assertEqual(q["encryption"], ["mlkem768x25519plus.native"])
        self.assertEqual(q["pbk"], ["PUBKEY123"])
        self.assertEqual(q["mode"], ["packet-up"])
        parsed = protocols.parse_share_link(link)
        self.assertEqual(parsed["protocol"], "vless")
        self.assertEqual(parsed["params"]["encryption"], "mlkem768x25519plus.native")
        self.assertEqual(parsed["params"]["xhttp_mode"], "packet-up")
        self.assertEqual(parsed["params"]["pbk"], "PUBKEY123")

    def test_vless_defaults_match_xray_recipe(self):
        n = _node("vless", type="tcp", security="reality", pbk="PBK")
        link = protocols.build(n, _ctx())
        q = parse_qs(urlsplit(link).query)
        self.assertEqual(q["flow"], ["xtls-rprx-vision"])
        self.assertEqual(q["sni"], ["www.microsoft.com"])
        self.assertEqual(q["fp"], ["chrome"])
        self.assertTrue(protocols.is_deployed("vless", n["params"]))

    def test_vless_spx_defaults_to_root(self):
        # сервер рецепта ставит dest "/", клиент без spx не совпадёт с целью REALITY
        n = _node("vless", type="tcp", security="reality", pbk="PBK")
        q = parse_qs(urlsplit(protocols.build(n, _ctx())).query)
        self.assertEqual(q["spx"], ["/"])

    def test_vless_drops_flow_and_fp_outside_tcp_tls(self):
        # ws + reality: flow не имеет смысла, fp нужен только при tls/reality
        n = _node("vless", type="ws", security="reality", pbk="PBK", path="/ws")
        q = parse_qs(urlsplit(protocols.build(n, _ctx())).query)
        self.assertNotIn("flow", q)
        self.assertEqual(q["fp"], ["chrome"])
        n = _node("vless", type="tcp", security="none")
        q = parse_qs(urlsplit(protocols.build(n, _ctx())).query)
        self.assertNotIn("flow", q)
        self.assertNotIn("fp", q)

    def test_vless_xhttp_always_carries_mode(self):
        n = _node("vless", type="xhttp", security="reality", pbk="PBK")
        q = parse_qs(urlsplit(protocols.build(n, _ctx())).query)
        self.assertEqual(q["mode"], ["auto"])
        self.assertNotIn("flow", q)

    def test_xray_recipe_reality_parser_and_config(self):
        from agent import recipes

        class FakeAgent:
            def __init__(self):
                self.files = {}
                self.cmds = []

            def exists(self, path):
                return path in self.files

            def read(self, path):
                return self.files[path]

            def write(self, path, text, mode=0o600):
                self.files[path] = text

            def sh(self, cmd, check=True, stdin=None):
                self.cmds.append(cmd)
                if "x25519" in cmd:
                    return 0, "PrivateKey: PRIV_KEY_26\nPassword (PublicKey): PUB_KEY_26\nHash32: H\n"
                if "-test" in cmd:
                    cfg_path = cmd[-1]
                    assert cfg_path in self.files, "config must be written before xray run -test"
                    return 0, "ok"
                return 0, ""

        rec = recipes.RECIPES["vless"]
        ag = FakeAgent()
        p = recipes.Paths("/opt/qp", "/opt/qp/bin", "/etc/qp", "/var/lib/qp", "/etc/qp/secrets")
        node = {"id": 7, "host": "vpn.example.com", "port": 443, "params": {"type": "tcp", "security": "reality"}}
        changed = rec.config(ag, node, p, [{"user_id": "11111111-2222-4333-8444-555555555555"}])
        self.assertTrue(changed)
        facts = rec.facts(ag, node, p)
        self.assertEqual(facts["pbk"], "PUB_KEY_26")
        self.assertEqual(facts["sni"], "www.microsoft.com")
        cfg = json.loads(ag.files["/etc/qp/xray.json"])
        client = cfg["inbounds"][0]["settings"]["clients"][0]
        self.assertEqual(client["flow"], "xtls-rprx-vision")
        self.assertEqual(client["id"], protocols._vless_uuid(_ctx()))

        # A panel-supplied keypair used to generate a new short ID on each
        # config/facts call, making every REALITY handshake fail.
        node["params"].update(priv="PANEL_PRIVATE", pbk="PANEL_PUBLIC")
        rec.config(ag, node, p, [{"user_id": _ctx().user_uuid}])
        cfg = json.loads(ag.files["/etc/qp/xray.json"])
        sid = cfg["inbounds"][0]["streamSettings"]["realitySettings"]["shortIds"][0]
        self.assertEqual(rec.facts(ag, node, p)["sid"], sid)
        self.assertFalse(rec.config(ag, node, p, [{"user_id": _ctx().user_uuid}]))
        node["params"]["sid"] = "abcd"
        rec.config(ag, node, p, [{"user_id": _ctx().user_uuid}])
        self.assertEqual(rec.facts(ag, node, p)["sid"], "abcd")

    def test_hysteria2_gecko_roundtrip(self):
        n = _node(
            "hysteria2",
            sni="hy.example.com",
            alpn="h3",
            obfs="gecko",
            obfs_password="secret",
            min_packet_size=100,
            max_packet_size=500,
            mport="20000-30000",
            up_mbps=50,
            down_mbps=100,
            insecure=True,
        )
        link = protocols.build(n, _ctx())
        self.assertTrue(link.startswith("hysteria2://"))
        parsed = protocols.parse_share_link(link)
        self.assertEqual(parsed["protocol"], "hysteria2")
        self.assertEqual(parsed["params"]["obfs"], "gecko")
        self.assertEqual(parsed["params"]["min_packet_size"], 100)
        self.assertEqual(parsed["params"]["max_packet_size"], 500)
        self.assertEqual(parsed["params"]["mport"], "20000-30000")
        self.assertTrue(parsed["params"]["insecure"])

    def test_hysteria2_userpass_roundtrip(self):
        n = _node("hysteria2")
        link = protocols.build(n, _ctx())
        uri = urlsplit(link)
        self.assertEqual(uri.username, _ctx().user_uuid)
        self.assertEqual(uri.password, _ctx().cred("hysteria2"))
        parsed = protocols.parse_share_link(link)
        self.assertEqual(parsed["params"]["username"], _ctx().user_uuid)
        self.assertEqual(parsed["params"]["password"], _ctx().cred("hysteria2"))

    def test_hysteria2_recipe_uses_userpass_for_panel_users(self):
        from agent import recipes

        class FakeAgent:
            def __init__(self):
                self.files = {}

            def exists(self, path):
                return path in self.files

            def read(self, path):
                return self.files[path]

            def write(self, path, text, mode=0o600):
                self.files[path] = text

            def sh(self, cmd, check=True, stdin=None):
                if cmd[:2] == ["openssl", "req"]:
                    self.files[cmd[cmd.index("-keyout") + 1]] = "key"
                    self.files[cmd[cmd.index("-out") + 1]] = "cert"
                return 0, ""

        rec = recipes.RECIPES["hysteria2"]
        ag = FakeAgent()
        p = recipes.Paths("/opt/qp", "/opt/qp/bin", "/etc/qp", "/var/lib/qp", "/etc/qp/secrets")
        node = {"id": 7, "host": "hy.example.com", "port": 443, "params": {}}
        users = [{"user_id": _ctx().user_uuid, "cred": _ctx().cred("hysteria2")},
                 {"user_id": "user-2", "cred": "pass-2"}]
        rec.prepare(ag, dict(node, allowed=users), p)
        config = ag.files["/etc/qp/config.yml"]
        self.assertIn("type: userpass", config)
        self.assertIn("userpass:", config)
        self.assertIn(json.dumps(_ctx().user_uuid) + ": " + json.dumps(_ctx().cred("hysteria2")), config)
        self.assertIn('"user-2": "pass-2"', config)
        self.assertFalse(rec.config(ag, node, p, list(reversed(users))))
        self.assertTrue(rec.config(ag, node, p, users[:1]))
        self.assertNotIn('"user-2"', ag.files["/etc/qp/config.yml"])
        rec.config(ag, dict(node, params={"password": "shared"}), p, users)
        self.assertIn('  password: "shared"', ag.files["/etc/qp/config.yml"])

    def test_hysteria_import_preserves_userpass(self):
        link = "hysteria2://alice:secret@hy.example.com:443?sni=hy.example.com#HY"
        parsed = protocols.parse_share_link(link)
        rebuilt = protocols.build(parsed, _ctx())
        self.assertEqual(urlsplit(rebuilt).username, "alice")
        self.assertEqual(urlsplit(rebuilt).password, "secret")

    def test_hysteria_self_signed_pin_link(self):
        pin = "ab" * 32
        q = parse_qs(urlsplit(protocols.build(_node("hysteria2", pin_sha256=pin, self_signed="1"), _ctx())).query)
        self.assertEqual(q["pinSHA256"], [pin])
        self.assertEqual(q["insecure"], ["1"])

    def test_trojan_link_imports_as_custom(self):
        # протокол Trojan удалён; trojan://-ссылка импортируется как произвольная
        parsed = protocols.parse_share_link("trojan://pw@tr.example.com:443?security=reality&pbk=TRPBK&sid=01&spx=%2Fr#TR")
        self.assertEqual(parsed["protocol"], "custom")
        self.assertEqual(parsed["host"], "tr.example.com")
        self.assertEqual(parsed["port"], 443)
        self.assertIn("trojan://", parsed["params"]["share_link"])

    def test_vmess_link_imports_as_custom(self):
        # протокол VMess удалён; vmess://-ссылка импортируется как произвольная
        parsed = protocols.parse_share_link(
            "vmess://" + base64.b64encode(json.dumps(
                {"v": "2", "ps": "n", "add": "vm.example.com", "port": "443", "id": "u-1",
                 "net": "ws", "tls": "tls", "sni": "vm.example.com", "path": "/x"}).encode()).decode())
        self.assertEqual(parsed["protocol"], "custom")
        self.assertEqual(parsed["host"], "vm.example.com")
        self.assertEqual(parsed["port"], 443)
        self.assertIn("vmess://", parsed["params"]["share_link"])

    def test_shadowsocks_roundtrip(self):
        n = _node("shadowsocks", port=8388, method="aes-256-gcm", password="pw")
        link = protocols.build(n, _ctx())
        self.assertTrue(link.startswith("ss://"))
        parsed = protocols.parse_share_link(link)
        self.assertEqual(parsed["protocol"], "shadowsocks")
        self.assertEqual(parsed["params"]["method"], "aes-256-gcm")
        self.assertEqual(parsed["params"]["password"], "pw")

    def test_tuic_link_imports_as_custom(self):
        # протокол TUIC удалён (Hysteria2 - лучшая замена); tuic://-ссылка импортируется как произвольная
        parsed = protocols.parse_share_link("tuic://11111111-2222-4333-8444-555555555555:pw@tuic.example.com:443?congestion_control=bbr#EU-TUIC")
        self.assertEqual(parsed["protocol"], "custom")
        self.assertEqual(parsed["host"], "tuic.example.com")
        self.assertEqual(parsed["port"], 443)
        self.assertIn("tuic://", parsed["params"]["share_link"])

    def test_amneziawg_and_presets(self):
        for preset in ("minimal", "light", "standard", "strong", "site"):
            raw = {"awg_preset": preset, "sni": "www.microsoft.com", "mtu": "1280"}
            validated = protocols.validate_form("amneziawg", raw)
            self.assertIn("Jc", validated)
            self.assertLessEqual(validated["Jmin"], validated["Jmax"])
            n = _node(
                "amneziawg",
                port=51820,
                server_public_key="SERVERPUBKEY==",
                wg_pool="10.8.0.0/24",
                **validated,
            )
            link = protocols.build(n, _ctx(seq=2))
            self.assertTrue(link.startswith("amneziawg://"))
            body = base64.urlsafe_b64decode(link[len("amneziawg://"):].split("#")[0] + "==").decode("utf-8")
            self.assertIn("10.8.0.4/32", body)
            if preset == "site":
                self.assertIn("I1 =", body)

    def test_other_protocols_build(self):
        key64 = "a" * 64
        cases = [
            _node("naive"),
            _node("snolc", port=8444, public_key="01" * 32),
            _node("mieru", port=8445, transport="UDP"),
            _node("openflux", transport="yandex", doc_url="https://docs.yandex.ru/d/123"),
            _node("vkturn", port=56001, obf_key="k1", exit_link="vless://x@1.2.3.4:443"),
            _node("freeturn", port=56000, obf_key="k2", wg_conf="[Interface]\nPrivateKey=a\n"),
            _node("masterdns", port=53, domains="v.example.com", key="mdnskey"),
            _node("qwdtt", port=56000, password="pw"),
            _node("csqtt", port=56000, password="pw", hashes=["h1", "h2"]),
            _node("olcrtc", provider="jitsi", transport="datachannel", room="https://meet.jit.si/test", key=key64),
            _node("trusttunnel", hostname="tt.example.com", client_proto="http2"),
            _node("custom", share_link="anytls://pw@any.example.com:443"),
        ]
        for n in cases:
            link = protocols.build(n, _ctx())
            self.assertIn("://", link, msg=f"bad link for {n['protocol']}: {link}")

    def test_validation_errors(self):
        with self.assertRaises(ValueError):
            protocols.validate_form("vless", {"security": "none", "extra": "{bad json"})
        with self.assertRaises(ValueError):
            protocols.validate_form("hysteria2", {"obfs": "gecko", "min_packet_size": "500", "max_packet_size": "100"})
        with self.assertRaises(ValueError):
            protocols.validate_form("amneziawg", {"mtu": "2000"})
        with self.assertRaises(ValueError):
            protocols.validate_form("amneziawg", {"Jmin": "100", "Jmax": "10"})
        with self.assertRaises(ValueError):
            protocols.validate_form("amneziawg", {"H1": "1", "H2": "1", "H3": "3", "H4": "4"})

    def test_parse_fallback_to_custom(self):
        parsed = protocols.parse_share_link("anytls://pass@example.org:8443#MyAny")
        self.assertEqual(parsed["protocol"], "custom")
        self.assertEqual(parsed["name"], "MyAny")
        self.assertEqual(parsed["params"]["share_link"], "anytls://pass@example.org:8443#MyAny")

    def test_preview_link(self):
        ok_link, ok_err = protocols.preview_link(_node("shadowsocks"), b"sec")
        self.assertTrue(ok_link and ok_link.startswith("ss://"))
        self.assertIsNone(ok_err)
        bad_link, bad_err = protocols.preview_link(_node("vless", security="reality"), b"sec")
        self.assertIsNone(bad_link)
        self.assertTrue(bad_err)


if __name__ == "__main__":
    unittest.main()
