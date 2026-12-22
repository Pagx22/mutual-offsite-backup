"""Render the real Compose project without a Docker daemon or extra Python libs."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("manage", ROOT / "scripts/manage.py")
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)


class ComposeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("docker"):
            raise unittest.SkipTest("Docker Compose CLI unavailable")
        try:
            subprocess.run(["docker", "compose", "version"], check=True, capture_output=True)
        except subprocess.SubprocessError:
            raise unittest.SkipTest("Docker Compose CLI unavailable")

    def render(self, local=False):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            cfg = {"state": td, "sources": [{"path": str(p / "source")}], "local": None}
            if local:
                cfg["local"] = {"path": str(p / "disk2"), "enabled": True}
            overlay = p / "mounts.json"
            overlay.write_text(json.dumps(m.source_mounts(cfg)))
            result = subprocess.run(["docker", "compose", "--project-directory", str(ROOT),
                                     "--env-file", str(ROOT / ".env.example"), "-f", str(ROOT / "compose.yaml"),
                                     "-f", str(overlay), "config", "--format", "json"],
                                    capture_output=True, text=True, check=True,
                                    env={**os.environ, "STATE_DIR": td, "GUI_BIND": "127.0.0.1"})
            return json.loads(result.stdout)

    def test_remote_only_compose_renders_one_pinned_service(self):
        doc = self.render()
        self.assertEqual(list(doc["services"]), ["backrest"])
        self.assertEqual(doc["services"]["backrest"]["image"], m.IMAGE)

    def test_source_readonly_and_no_socket_or_incoming_disk(self):
        service = self.render()["services"]["backrest"]
        self.assertTrue(service["read_only"])
        volumes = service["volumes"]
        self.assertTrue(all(x["read_only"] for x in volumes if x["target"].startswith("/sources/")))
        self.assertFalse(any("docker.sock" in x["source"] or "incoming" in x["target"] for x in volumes))
        # Compose's canonical JSON omits false fields (short syntax would set true).
        self.assertTrue(all(not x.get("bind", {}).get("create_host_path", False) for x in volumes))

    def test_loopback_bootstrap(self):
        self.assertEqual(self.render()["services"]["backrest"]["ports"][0]["host_ip"], "127.0.0.1")

    def test_optional_local_is_only_writable_repository_bind(self):
        volumes = self.render(local=True)["services"]["backrest"]["volumes"]
        repo = next(x for x in volumes if x["target"] == "/repos/local")
        self.assertFalse(repo.get("read_only", False))
        marker = next(x for x in volumes if x["target"] == "/local-guard")
        self.assertTrue(marker["read_only"])


if __name__ == "__main__": unittest.main(verbosity=2)
