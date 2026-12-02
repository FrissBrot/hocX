"""infra/garage/bootstrap.py (storage-init): Secrets kommen im Release-Stack als *_FILE.

1.2.0 las GARAGE_ADMIN_TOKEN nur aus der Umgebung, Compose übergibt aber GARAGE_ADMIN_TOKEN_FILE -
storage-init meldete "nicht gesetzt", beendete sich mit Exit 0 und Garage blieb ohne Schlüssel
und Buckets (AccessDenied bei jedem Zugriff).
"""

import importlib.util
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

BOOTSTRAP = Path(__file__).resolve().parents[2] / "infra" / "garage" / "bootstrap.py"
KEYS = (
    "GARAGE_ADMIN_TOKEN", "GARAGE_ADMIN_TOKEN_FILE", "LOCAL_S3_ACCESS_KEY", "LOCAL_S3_SECRET_KEY",
    "LOCAL_S3_SECRET_KEY_FILE", "LOCAL_S3_ABGABEBOX_ACCESS_KEY", "LOCAL_S3_ABGABEBOX_SECRET_KEY",
    "LOCAL_S3_PHOTO_WORKER_ACCESS_KEY", "LOCAL_S3_PHOTO_WORKER_SECRET_KEY", "LOCAL_S3_PHOTO_WORKER_SECRET_KEY_FILE",
)


def load(env: dict[str, str]):
    clean = {key: value for key, value in os.environ.items() if key not in KEYS}
    with mock.patch.dict(os.environ, {**clean, **env}, clear=True):
        spec = importlib.util.spec_from_file_location("garage_bootstrap", BOOTSTRAP)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module


class GarageBootstrapTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def secret(self, name: str, value: str) -> str:
        path = Path(self.tmp.name) / name
        path.write_text(value + "\n", encoding="utf-8")
        return str(path)

    def test_admin_token_from_secret_file(self):
        module = load({"GARAGE_ADMIN_TOKEN_FILE": self.secret("token", "abc123")})
        self.assertEqual(module.TOKEN, "abc123")

    def test_admin_token_from_environment(self):
        self.assertEqual(load({"GARAGE_ADMIN_TOKEN": "direct"}).TOKEN, "direct")

    def test_nothing_configured_skips_quietly(self):
        module = load({})
        with mock.patch.object(module, "wait_ready") as wait_ready:
            module.main()
        wait_ready.assert_not_called()

    def test_partial_configuration_fails(self):
        module = load({"LOCAL_S3_ACCESS_KEY": "GK0123", "LOCAL_S3_SECRET_KEY_FILE": self.secret("s", "x")})
        with mock.patch.dict(os.environ, {"LOCAL_S3_ACCESS_KEY": "GK0123",
                                          "LOCAL_S3_SECRET_KEY_FILE": self.secret("s", "x")}):
            with self.assertRaises(SystemExit) as raised:
                module.main()
        self.assertEqual(raised.exception.code, 1)

    def test_photo_worker_key_gets_read_only_on_both_buckets(self):
        """Security-Audit M21/F-04: der Foto-Worker-Schlüssel darf lesen, nie schreiben/löschen."""
        env = {
            "GARAGE_ADMIN_TOKEN": "t", "LOCAL_S3_ACCESS_KEY": "GKmain", "LOCAL_S3_SECRET_KEY": "s1",
            "LOCAL_S3_PHOTO_WORKER_ACCESS_KEY": "GKphoto", "LOCAL_S3_PHOTO_WORKER_SECRET_KEY_FILE": self.secret("p", "s3"),
        }
        module = load(env)
        calls = []

        def fake_call(method, path, body=None, allow_404=False):
            calls.append((method, path, body))
            if path.startswith("/v2/GetKeyInfo"):
                return None  # Schlüssel noch unbekannt -> ImportKey
            if path.startswith("/v2/GetBucketInfo"):
                return {"id": "bucket-main" if "hocx-main" in path else "bucket-box"}
            return {}

        with mock.patch.dict(os.environ, env), mock.patch.object(module, "call", side_effect=fake_call), \
                mock.patch.object(module, "wait_ready", return_value={}), mock.patch.object(module, "ensure_layout"):
            module.main()
        imported = [body for _m, path, body in calls if path == "/v2/ImportKey" and body["accessKeyId"] == "GKphoto"]
        self.assertEqual(len(imported), 1)
        photo = [(path, body) for _m, path, body in calls if body and body.get("accessKeyId") == "GKphoto" and "Bucket" in path]
        allowed = [body for path, body in photo if path == "/v2/AllowBucketKey"]
        denied = [body for path, body in photo if path == "/v2/DenyBucketKey"]
        self.assertEqual({body["bucketId"] for body in allowed}, {"bucket-main", "bucket-box"})
        self.assertTrue(all(body["permissions"] == {"read": True, "write": False, "owner": False} for body in allowed))
        self.assertEqual({body["bucketId"] for body in denied}, {"bucket-main", "bucket-box"})
        self.assertTrue(all(body["permissions"]["write"] and body["permissions"]["owner"] for body in denied))


if __name__ == "__main__":
    unittest.main()
