"""Receiver fail-closed behavior and native-client isolation regressions."""
import base64
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import client
import hub
import manage as m


class HubSafetyTests(unittest.TestCase):
    def test_public_key_rejects_authorized_keys_options_and_extra_lines(self):
        blob = b"\x00\x00\x00\x0bssh-ed25519\x00\x00\x00\x20" + bytes(range(32))
        key = "ssh-ed25519 " + base64.b64encode(blob).decode()
        self.assertEqual(hub.public_key(key + " comment"), key)
        for bad in ("command=evil " + key, key + "\n" + key, "ssh-ed25519 !!!"):
            with self.assertRaises(RuntimeError):
                hub.public_key(bad)

    def test_create_volume_never_adopts_an_existing_directory(self):
        with tempfile.TemporaryDirectory() as td, patch.object(m, "verify_fs"):
            reserved = Path(td) / "reserved"
            reserved.mkdir()
            sentinel = reserved / "owner-data"
            sentinel.write_text("keep")
            with self.assertRaises(FileExistsError):
                hub.create_volume({"mount": td}, "reserved")
            self.assertEqual(sentinel.read_text(), "keep")

    def test_verify_rejects_missing_marker_symlink_and_readonly_disk(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            volume = root / "reserved"
            volume.mkdir()
            cfg = {"disk": {"mount": td, "path": str(volume), "token": "expected"}}
            fs = {"mount": td}
            with patch.object(m, "verify_fs", return_value=fs), patch.object(m, "trusted_root_path"), patch.object(m, "output", return_value="rw,noatime"):
                with self.assertRaises(OSError): hub.verify(cfg)
                (volume / ".volume-id").write_text("wrong")
                with self.assertRaises(RuntimeError): hub.verify(cfg)
                (volume / ".volume-id").write_text("expected")
                self.assertEqual(hub.verify(cfg), fs)
                with patch.object(m, "output", return_value="ro,noatime"):
                    with self.assertRaises(RuntimeError): hub.verify(cfg)
                link = root / "link"
                link.symlink_to(volume)
                cfg["disk"]["path"] = str(link)
                with self.assertRaises(RuntimeError): hub.verify(cfg)

    def test_sftp_configuration_prohibits_shell_password_and_forwarding(self):
        cfg = {"port": 2022, "host": "hub.example.invalid", "clients": {"a": {"user": "mob-a"}}}
        text = hub.sshd_config(Path("/var/lib/example"), cfg)
        for directive in ("ForceCommand internal-sftp -d /repo -u 077", "DisableForwarding yes",
                          "PasswordAuthentication no", "PermitTTY no", "AuthorizedKeysFile none",
                          "AuthorizedKeysCommandUser root", "AllowUsers mob-a"):
            self.assertIn(directive, text)
        self.assertNotIn("/etc/ssh/sshd_config", text)

    def test_receiver_guard_applies_to_nonbackup_restic_operations(self):
        script = (m.ROOT / "scripts/restic-guard.sh").read_text()
        self.assertIn("/repos/hub|/repos/hub/*) /scripts/guard.sh hub", script)
        # The dispatch must precede the backup-only block, protecting init/prune too.
        self.assertLess(script.index("/scripts/guard.sh hub"), script.index('if "$backup"'))

    def test_hub_bind_cannot_create_a_missing_host_path(self):
        cfg = {"host": "hub.example.invalid", "disk": {"path": "/mnt/fixture/owned"}}
        service = hub.overlay(cfg)["services"]["backrest"]
        self.assertFalse(service["volumes"][0]["bind"]["create_host_path"])
        self.assertEqual(service["volumes"][0]["source"], cfg["disk"]["path"])
        self.assertTrue(all(not p.startswith("0.0.0.0") for p in service["ports"]))


class ClientSafetyTests(unittest.TestCase):
    def test_upstream_gui_folder_choice_is_pinned_and_private_state_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            state = root / "state"
            source = root / "documents"
            (state / "config").mkdir(parents=True)
            source.mkdir()
            cfg = {"name": "fixture", "sources": []}
            data = {"plans": [{"id": "fixture-data", "paths": [str(source)], "excludes": []}]}
            m.save(state / "config/config.json", data)
            with patch.object(client, "fs_identity", return_value={"uuid": "source-volume", "readonly": False}), patch.object(client.sys, "platform", "darwin"):
                client.refresh_gui_sources(state, cfg)
                self.assertEqual(cfg["sources"][0]["path"], str(source))
                self.assertEqual(cfg["sources"][0]["uuid"], "source-volume")
                data["plans"][0]["paths"] = [str(state)]
                m.save(state / "config/config.json", data)
                with self.assertRaises(RuntimeError): client.refresh_gui_sources(state, cfg)

    def test_gui_folder_backup_accepts_sqlite_without_exports_or_exclusions(self):
        import sqlite3
        import contextlib
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            source = root / "documents"
            source.mkdir()
            state = root / "state"
            (state / "config").mkdir(parents=True)
            with contextlib.closing(sqlite3.connect(source / "live.sqlite")) as connection:
                connection.execute("CREATE TABLE fixture(value TEXT)")
                connection.execute("INSERT INTO fixture VALUES ('ordinary file backup')")
                connection.commit()
            original = (source / "live.sqlite").read_bytes()
            config = {"plans": [{"id": "fixture-data", "paths": [str(source)], "excludes": []}]}
            m.save(state / "config/config.json", config)
            cfg = {"name": "fixture", "sources": []}
            with patch.object(client, "fs_identity", return_value={"uuid": "source-volume", "readonly": False}), patch.object(client.sqlite3, "connect", side_effect=AssertionError("No implicit export")):
                client.refresh_gui_sources(state, cfg)
            self.assertEqual(cfg["sources"][0]["path"], str(source))
            self.assertEqual((source / "live.sqlite").read_bytes(), original)
            self.assertEqual(json.loads((state / "config/config.json").read_text()), config)
            self.assertNotIn("databaseJobs", cfg)

    def test_native_sqlite_export_captures_wal_and_preserves_previous_on_failure(self):
        import sqlite3
        with tempfile.TemporaryDirectory() as td:
            state = Path(td)
            original = state / "live.sqlite"
            connection = sqlite3.connect(original)
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute("CREATE TABLE fixture(value TEXT)")
            connection.execute("INSERT INTO fixture VALUES ('uncheckpointed')")
            connection.commit()
            cfg = {"databaseJobs": [{"name": "fixture", "type": "sqlite", "path": str(original), "sourceUuid": "fixture-volume"}]}
            with patch.object(client, "fs_identity", return_value={"uuid": "fixture-volume"}):
                client.dump_databases(state, cfg)
            output = state / "dumps/fixture.sqlite"
            import contextlib
            with contextlib.closing(sqlite3.connect(output)) as restored:
                self.assertEqual(restored.execute("SELECT value FROM fixture").fetchone()[0], "uncheckpointed")
            previous = output.read_bytes()
            with patch.object(client, "fs_identity", return_value={"uuid": "wrong-volume"}):
                with self.assertRaises(RuntimeError): client.dump_databases(state, cfg)
            self.assertEqual(output.read_bytes(), previous)
            connection.close()

    def test_client_state_rejects_checkout_and_overpermissive_directory(self):
        with self.assertRaises(RuntimeError): client.private_state(m.ROOT / "fixture-state")
        with tempfile.TemporaryDirectory() as td:
            os.chmod(td, 0o755)
            with self.assertRaises(RuntimeError): client.private_state(td)

    def test_guard_rejects_changed_source_uuid(self):
        cfg = {"sources": [{"path": "/fixture", "uuid": "original"}], "rootUuid": "original"}
        with patch.object(Path, "is_dir", return_value=True), patch.object(client, "fs_identity", return_value={"uuid": "changed", "readonly": False}):
            with self.assertRaises(RuntimeError): client.guard(Path("/state"), cfg)

    def test_readonly_linux_root_blocks_backup(self):
        with patch.object(client.sys, "platform", "linux"), patch.object(client, "fs_identity", return_value={"uuid": "same", "readonly": True}):
            with self.assertRaises(RuntimeError):
                client.guard(Path("/state"), {"rootUuid": "same", "sources": []})

    def test_state_containing_source_rejected_without_config_changes(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            state = root / "state"
            state.mkdir()
            with self.assertRaises(RuntimeError): client.sources(state, {}, [str(root)])
            self.assertFalse((state / "client.json").exists())

    def test_ssh_command_quotes_native_macos_path_spaces(self):
        import shlex
        path = Path("/Users/example/Library/Application Support/backup")
        argv = shlex.split(client.ssh_command(path))
        self.assertEqual(argv[2], str(path / "ssh/config"))
        self.assertEqual(argv[-3:], ["hub-backup", "-s", "sftp"])

    def test_upstream_default_sftp_args_cannot_conflict_with_pinned_transport(self):
        result = client.transport_argv(Path("/private state"), ["cat", "config", "-o", "sftp.args=-oBatchMode=yes", "--json"])
        self.assertEqual(result[2:], ["cat", "config", "--json"])
        self.assertIn("sftp.command=", result[1])
        with self.assertRaises(RuntimeError):
            client.transport_argv(Path("/state"), ["-o", "sftp.args=-F /unknown", "snapshots"])

    def test_native_restic_options_roundtrip_quotes_and_commas(self):
        import csv
        import shlex
        path = Path("/Users/owner's files, backup/state")
        result = client.transport_argv(path, ["snapshots"])
        decoded = next(csv.reader([result[1]]))[0]
        argv = shlex.split(decoded.split("=", 1)[1])
        self.assertEqual(argv[2], str(path / "ssh/config"))

    def test_backup_path_parser_does_not_confuse_flag_values_with_sources(self):
        help_text = '''Flags:
  -e, --exclude pattern   exclude files
      --json              JSON output
      --host string       snapshot host
  -r, --repo repository   repository
      --option key=value  extended option
'''
        with patch.object(m, "output", return_value=help_text):
            actual = client.backup_paths(Path("/restic"), ["--repo", "sftp:alias:/repo", "backup", "--json", "/source with spaces", "--exclude", "/not-an-input", "--host", "backup"])
            self.assertEqual(actual, ["/source with spaces"])

    def test_actual_backup_cannot_bypass_plan_using_an_extra_source(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td).resolve()
            state = root / "state"
            approved = root / "approved"
            forbidden = root / "other"
            state.mkdir(); approved.mkdir(); forbidden.mkdir()
            cfg = {"sources": [{"path": str(approved)}]}
            client.validate_backup_paths(state, cfg, [str(approved)])
            with self.assertRaises(RuntimeError): client.validate_backup_paths(state, cfg, [str(forbidden)])
            with self.assertRaises(RuntimeError): client.validate_backup_paths(state, cfg, [str(state)])


if __name__ == "__main__": unittest.main()
