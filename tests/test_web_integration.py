"""FastAPI integration tests for YPtun Panel routes."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PANEL_DIR = Path(__file__).resolve().parent.parent
if str(PANEL_DIR) not in sys.path:
    sys.path.insert(0, str(PANEL_DIR))

try:
    from fastapi.testclient import TestClient
    from app import core, web
    HAS_FASTAPI = True
except ModuleNotFoundError:
    HAS_FASTAPI = False


@unittest.skipUnless(HAS_FASTAPI, "fastapi is not installed in this environment")
class TestWebIntegration(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = os.path.join(self.tmp.name, "panel.db")
        os.environ["PANEL_DATA"] = self.tmp.name
        os.environ["PANEL_SECRET"] = "a" * 32
        os.environ["PANEL_SESSION_SECRET"] = "b" * 32
        os.environ["PANEL_PUBLIC_URL"] = "http://panel.example.test"
        os.environ["PANEL_ARTIFACTS"] = os.path.join(self.tmp.name, "artifacts")
        conn = core.connect(self.db_path)
        conn.execute(
            "INSERT INTO admins(login, pass_hash, role) VALUES(?,?,?)",
            ("admin", core.hash_password("StrongTestPass!123"), "admin"),
        )
        conn.commit()
        conn.close()
        self.app = web.create_app(db_path=self.db_path)
        self.client = TestClient(self.app)
        resp = self.client.post(
            "/admin/login",
            data={"login": "admin", "password": "StrongTestPass!123"},
            follow_redirects=False,
        )
        self.assertEqual(resp.status_code, 303)

    def tearDown(self):
        os.environ.pop("PANEL_DATA", None)
        self.tmp.cleanup()

    def test_health(self):
        r = self.client.get("/api/v1/health")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["ok"], True)

    def test_import_link_single_and_preview_and_bad_port(self):
        link = "tuic://11111111-2222-4333-8444-555555555555:pw@tuic.example.com:443?congestion_control=bbr&udp_relay_mode=native#EU-TUIC"
        r = self.client.post("/admin/nodes/import-link", data={"links": link}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertIn("/admin/nodes/", r.headers["location"])
        node_url = r.headers["location"]
        page = self.client.get(node_url)
        self.assertEqual(page.status_code, 200)
        self.assertIn("tuic://", page.text)

        bad = self.client.post(
            f"{node_url}/settings",
            data={"name": "EU-TUIC", "host": "tuic.example.com", "port": "99999", "enabled": "1"},
        )
        self.assertIn(bad.status_code, (200, 400))

    def test_import_link_batch(self):
        links = "\n".join([
            "ss://YWVzLTI1Ni1nY206cHc=@ss.example.com:8388#SSNode",
            "hysteria2://pw@hy.example.com:443?sni=hy.example.com#HYNode",
        ])
        r = self.client.post("/admin/nodes/import-link", data={"links": links}, follow_redirects=False)
        self.assertEqual(r.status_code, 303)
        self.assertEqual(r.headers["location"], "/admin/nodes")
        nodes_page = self.client.get("/admin/nodes")
        self.assertIn("ss.example.com", nodes_page.text)
        self.assertIn("hy.example.com", nodes_page.text)
        self.assertEqual(len(core.list_nodes(core.connect(self.db_path))), 2)

    def test_artifacts_upload_and_delete(self):
        upload = self.client.post(
            "/admin/artifacts",
            files={"file": ("snolc-server-linux-amd64.gz", b"a" * 2048, "application/gzip")},
            follow_redirects=False,
        )
        self.assertEqual(upload.status_code, 303)
        art_page = self.client.get("/admin/artifacts")
        self.assertEqual(art_page.status_code, 200)
        self.assertIn("snolc-server-linux-amd64.gz", art_page.text)

        dele = self.client.post(
            "/admin/artifacts/delete",
            data={"name": "snolc-server-linux-amd64.gz"},
            follow_redirects=False,
        )
        self.assertEqual(dele.status_code, 303)
        self.assertEqual(core.list_artifacts(), [])


if __name__ == "__main__":
    unittest.main()
