"""Tests for artifacts_sync / core artifact management."""

from __future__ import annotations

import io
import os
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PANEL_DIR = Path(__file__).resolve().parent.parent
if str(PANEL_DIR) not in sys.path:
    sys.path.insert(0, str(PANEL_DIR))

from app import artifacts_sync, core


class TestArtifacts(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_env = os.environ.get("PANEL_DATA")
        os.environ["PANEL_DATA"] = self.tmp.name
        self._dir_patch = mock.patch.object(core, "artifact_dir", return_value=self.tmp.name)
        self._dir_patch.start()

    def tearDown(self):
        self._dir_patch.stop()
        if self.old_env is None:
            os.environ.pop("PANEL_DATA", None)
        else:
            os.environ["PANEL_DATA"] = self.old_env
        self.tmp.cleanup()

    def test_save_list_delete_and_traversal_blocked(self):
        data = b"x" * 2048
        core.save_artifact("snolc-server-linux-amd64.gz", data)
        items = core.list_artifacts()
        self.assertEqual([x["name"] for x in items], ["snolc-server-linux-amd64.gz"])
        self.assertTrue(core.delete_artifact("snolc-server-linux-amd64.gz"))
        self.assertFalse(core.delete_artifact("snolc-server-linux-amd64.gz"))
        self.assertEqual(core.list_artifacts(), [])
        with self.assertRaises(core.PanelError):
            core.delete_artifact("../evil.gz")

    def test_sync_from_github_bundle_arch_filter(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tf:
            for name in ("snolc-server-linux-amd64.gz", "snolc-server-linux-arm64.gz", "ignored.txt"):
                raw = b"z" * 2048
                ti = tarfile.TarInfo(name=name)
                ti.size = len(raw)
                tf.addfile(ti, io.BytesIO(raw))
        bundle_bytes = buf.getvalue()
        fake_release = {
            "tag_name": "v4.0.6",
            "assets": [{"name": "yptun-panel-artifacts-linux.tar.gz", "browser_download_url": "https://example.invalid/bundle.tar.gz"}],
        }
        db = core.connect(os.path.join(self.tmp.name, "test.db"))
        try:
            with mock.patch.object(artifacts_sync, "_release", return_value=fake_release), \
                 mock.patch.object(artifacts_sync, "_download", return_value=bundle_bytes):
                tag, saved = artifacts_sync.sync_from_github(db, "admin", tag="v4.0.6", arch_filter="amd64")
            self.assertEqual(tag, "v4.0.6")
            self.assertEqual(saved, ["snolc-server-linux-amd64.gz"])
        finally:
            db.close()

    def test_fetch_xray_arch_filter(self):
        import zipfile

        def zip_bytes(_url: str) -> bytes:
            zbuf = io.BytesIO()
            with zipfile.ZipFile(zbuf, "w") as zf:
                zf.writestr("xray", b"\x7fELF" + os.urandom(4096))
            return zbuf.getvalue()

        fake_rel = {"assets": [
            {"name": "Xray-linux-64.zip", "browser_download_url": "https://example.invalid/xray64.zip"},
            {"name": "Xray-linux-arm64-v8a.zip", "browser_download_url": "https://example.invalid/xrayarm.zip"},
        ]}
        with mock.patch.object(artifacts_sync, "_release", return_value=fake_rel), \
             mock.patch.object(artifacts_sync, "_download", side_effect=zip_bytes):
            saved = artifacts_sync.fetch_core("vless", "amd64")["saved"]
        self.assertEqual(saved, ["xray-server-linux-amd64.gz"])
        self.assertIn("xray-server-linux-amd64.gz", [x["name"] for x in core.list_artifacts()])
        core.delete_artifact("xray-server-linux-amd64.gz")

    def test_fetch_hysteria_uses_exact_asset_and_architecture(self):
        fake_rel = {"assets": [
            {"name": "hysteria-linux-amd64-avx", "browser_download_url": "https://example.invalid/avx"},
            {"name": "hysteria-linux-amd64", "browser_download_url": "https://example.invalid/amd64"},
        ]}
        elf = b"\x7fELF" + os.urandom(4096)
        with mock.patch.object(artifacts_sync, "_release", return_value=fake_rel), \
             mock.patch.object(artifacts_sync, "_download", return_value=elf) as download:
            saved = artifacts_sync.fetch_core("hysteria2", "amd64")["saved"]
        download.assert_called_once_with("https://example.invalid/amd64")
        self.assertEqual(saved, ["hysteria-server-linux-amd64.gz"])
        core.delete_artifact("hysteria-server-linux-amd64.gz")


if __name__ == "__main__":
    unittest.main()
