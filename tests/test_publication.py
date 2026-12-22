"""Ensure deleted sensitive fixtures are still detected in Git history."""
import contextlib
import importlib.util
import io
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("audit", ROOT / "scripts/audit-publication.py")
audit = importlib.util.module_from_spec(spec); spec.loader.exec_module(audit)


@unittest.skipUnless(shutil.which("git"), "Git unavailable")
class PublicationTests(unittest.TestCase):
    def test_removed_private_address_in_old_commit_still_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            def git(*args):
                subprocess.run(["git", "-C", td, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", *args], check=True, capture_output=True)
            git("init", "-q")
            (p / "removed.txt").write_text(".".join(["192", "168", "255", "254"]))
            git("add", "removed.txt"); git("commit", "-qm", "fixture containing private address")
            git("rm", "removed.txt"); git("commit", "-qm", "remove fixture")
            errors = io.StringIO()
            with patch.object(audit, "ROOT", p), contextlib.redirect_stderr(errors), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(audit.main(), 1)
            self.assertIn("removed.txt", errors.getvalue())
            self.assertNotIn(".".join(["192", "168", "255", "254"]), errors.getvalue())

    def test_staged_env_file_rejected_without_printing_value(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            subprocess.run(["git", "-C", td, "init", "-q"], check=True)
            (p / ".env").write_text("VALUE=fixture-sensitive-placeholder\n")
            subprocess.run(["git", "-C", td, "add", ".env"], check=True)
            errors = io.StringIO()
            with patch.object(audit, "ROOT", p), contextlib.redirect_stderr(errors), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(audit.main(), 1)
            self.assertIn("forbidden path", errors.getvalue())
            self.assertNotIn("fixture-sensitive-placeholder", errors.getvalue())


if __name__ == "__main__": unittest.main(verbosity=2)
