"""Offline safety tests. These do not claim to test actual Linux disks/SFTP."""
import copy
import importlib.util
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("manage", ROOT / "scripts/manage.py")
m = importlib.util.module_from_spec(spec)
spec.loader.exec_module(m)


def fs(disk, point="/"):
    return {"physical": [disk], "mount": point, "uuid": "fixture-uuid", "device": "8:1", "mount_id": "42"}


def config():
    return {"state": "/var/lib/backup-fixture", "instance": "test-endpoint", "system_fs": fs("/dev/source"),
            "sources": [{"path": "/srv/fixture", "fs": fs("/dev/source")}], "local": None, "incoming": None}


class LayoutTests(unittest.TestCase):
    def test_remote_only_needs_no_backup_disk(self):
        c = config()
        m.validate_layout(c)
        mounts = m.source_mounts(c)["services"]["backrest"]["volumes"]
        self.assertFalse(any(x["target"] == "/repos/local" for x in mounts))
        self.assertTrue(all(x["read_only"] for x in mounts))

    def test_same_physical_disk_different_partitions_rejected(self):
        c = config()
        c["local"] = fs("/dev/disk-b", "/mnt/local")
        c["incoming"] = fs("/dev/disk-b", "/mnt/incoming")
        with self.assertRaises(RuntimeError): m.validate_layout(c)

    def test_os_disk_cannot_be_backup_disk(self):
        c = config(); c["local"] = fs("/dev/source", "/mnt/partition")
        with self.assertRaises(RuntimeError): m.validate_layout(c)

    def test_raid_shared_member_rejected(self):
        c = config(); c["local"] = fs("/dev/other", "/mnt/local")
        c["local"]["physical"].append("/dev/source")
        with self.assertRaises(RuntimeError): m.validate_layout(c)

    def test_recursive_received_backup_rejected(self):
        c = config(); c["incoming"] = fs("/dev/other", "/srv/fixture/incoming")
        with self.assertRaises(RuntimeError): m.validate_layout(c)

    def test_whole_root_rejected(self):
        c = config(); c["sources"][0]["path"] = "/"
        with self.assertRaises(RuntimeError): m.validate_layout(c)

    def test_state_recursion_rejected(self):
        c = config(); c["state"] = "/srv/fixture/state"
        with self.assertRaises(RuntimeError): m.validate_layout(c)

    def test_separate_disks_accepted(self):
        c = config(); c["local"] = fs("/dev/local", "/mnt/local"); c["incoming"] = fs("/dev/incoming", "/mnt/incoming")
        m.validate_layout(c)

    def test_disabled_local_has_no_bind(self):
        c = config(); c["local"] = dict(fs("/dev/local", "/mnt/local"), enabled=False, path="/mnt/local/repo")
        self.assertFalse(m.local_enabled(c))
        self.assertNotIn("/repos/local", [x["target"] for x in m.source_mounts(c)["services"]["backrest"]["volumes"]])

    def test_public_host_and_shell_input_rejected(self):
        for value in ("example.com", "127.0.0.1", "localhost;id", "-oProxyCommand=id"):
            with self.subTest(value=value), self.assertRaises(RuntimeError): m.private_host(value)
        for value in ("/tmp/$(id)", "/tmp/a b", "relative", "/tmp/../etc"):
            with self.subTest(value=value), self.assertRaises(RuntimeError): m.safe_path(value, exists=False)

    def test_identifier_cannot_inject_sshd_or_dump_arguments(self):
        for value in ("a\nPermitRootLogin yes", "--file", "../a", "a b", ""):
            with self.subTest(value=value), self.assertRaises(RuntimeError): m.identifier(value)

    def test_database_raw_files_excluded(self):
        c = config(); c["raw_excludes"] = ["/srv/fixture/db", "/srv/fixture/app.sqlite", "/srv/fixture/app.sqlite-wal"]
        ex = m.excludes(c)
        self.assertIn("/sources/s000/db", ex)
        self.assertIn("/sources/s000/app.sqlite-wal", ex)

    def test_config_uses_secrets_auth_and_disabled_initial_schedules(self):
        c = config(); c["local"] = {"enabled": True}
        built = m.new_config(c, "admin", "$2y$fixture")
        self.assertFalse(built["auth"]["disabled"])
        self.assertEqual(built["repos"][0]["password"], "${file:/secrets/local.password}")
        self.assertFalse(built["repos"][0]["autoInitialize"])
        self.assertFalse(built["repos"][0]["autoUnlock"])
        self.assertEqual(built["plans"][0]["schedule"], {"disabled": True})
        self.assertNotIn("sync", built)

    def test_passwords_independent_and_preserved(self):
        with tempfile.TemporaryDirectory() as td:
            state = Path(td)
            m.password_file(state, "local"); m.password_file(state, "offsite")
            a = (state / "secrets/local.password").read_bytes()
            self.assertNotEqual(a, (state / "secrets/offsite.password").read_bytes())
            m.password_file(state, "local")
            self.assertEqual(a, (state / "secrets/local.password").read_bytes())
            self.assertEqual((state / "secrets/local.password").stat().st_mode & 0o777, 0o600)

    def test_uuid_not_fallback_mountpoint(self):
        expected = fs("/dev/local", "/mnt/local")
        with patch.object(m, "filesystem", return_value=fs("/dev/source", "/")):
            with self.assertRaises(RuntimeError): m.verify_fs(expected)

    def test_unregistered_sqlite_source_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            db = sqlite3.connect(Path(td) / "live.sqlite")
            db.execute("create table t(x)"); db.commit(); db.close()
            c = config(); c.update(sources=[{"path": td}], raw_excludes=[], db_jobs=[])
            with patch.object(m, "output", return_value=""):
                with self.assertRaises(RuntimeError): m.audit_databases(c)


class MountGuardTests(unittest.TestCase):
    def guard(self, mountinfo, token="expected", mode="local", role="local", expected_id="42"):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td)
            (p / "mountinfo").write_text(mountinfo)
            (p / "marker").write_text(token + "\n")
            (p / "guards").write_text(f"{role}\t{expected_id}\t8:1\t/mnt/fixture\t{p}/marker\texpected\n")
            return subprocess.run(["sh", ROOT / "scripts/guard.sh", mode], capture_output=True, text=True,
                                  env={**os.environ, "MOB_MOUNTINFO": str(p / "mountinfo"), "MOB_GUARDS": str(p / "guards")})

    def test_matching_mounted_disk(self):
        self.assertEqual(self.guard("42 1 8:1 / /mnt/fixture rw - ext4 /dev/test rw\n").returncode, 0)

    def test_absent_disk_no_fallback_to_os(self):
        self.assertEqual(self.guard("1 0 8:0 / / rw - ext4 /dev/root rw\n").returncode, 72)

    def test_remounted_disk_requires_recreate(self):
        self.assertEqual(self.guard("43 1 8:1 / /mnt/fixture rw - ext4 /dev/test rw\n").returncode, 72)

    def test_wrong_device_same_mountpoint_rejected(self):
        self.assertEqual(self.guard("42 1 8:2 / /mnt/fixture rw - ext4 /dev/wrong rw\n").returncode, 72)

    def test_wrong_marker_rejected(self):
        self.assertEqual(self.guard("42 1 8:1 / /mnt/fixture rw - ext4 /dev/test rw\n", token="wrong").returncode, 72)

    def test_no_local_guard_means_disabled_not_permission_to_write(self):
        self.assertEqual(self.guard("42 1 8:1 / /mnt/fixture rw - ext4 /dev/test rw\n", role="source").returncode, 72)

    def test_btrfs_subvolume_supported(self):
        self.assertEqual(self.guard("42 1 8:1 /@backups /mnt/fixture rw - btrfs /dev/test rw\n").returncode, 0)


class ConfigurationTransactionTests(unittest.TestCase):
    def test_selected_disk_other_files_are_preserved(self):
        with tempfile.TemporaryDirectory() as td:
            mount = Path(td)
            (mount / "existing-documents").mkdir()
            (mount / "existing-documents/report.txt").write_bytes(b"keep-existing-data")
            selected = fs("/dev/fixture", td)
            with patch.object(m, "verify_fs", return_value=copy.deepcopy(selected)):
                result = m.volume_dir(selected, "local")
            self.assertEqual((mount / "existing-documents/report.txt").read_bytes(), b"keep-existing-data")
            self.assertEqual(Path(result["path"]).name, "mutual-offsite-local")
            self.assertTrue((Path(result["path"]) / ".volume-id").is_file())
            self.assertEqual({x.name for x in mount.iterdir()}, {"existing-documents", "mutual-offsite-local"})

    def test_nonempty_reserved_folder_rejected_without_touching_files(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "mutual-offsite-incoming"
            path.mkdir(); (path / "existing.txt").write_bytes(b"untouched")
            selected = fs("/dev/fixture", td)
            with patch.object(m, "verify_fs", return_value=copy.deepcopy(selected)):
                with self.assertRaises(RuntimeError): m.volume_dir(selected, "incoming")
            self.assertEqual((path / "existing.txt").read_bytes(), b"untouched")
            self.assertFalse((path / ".volume-id").exists())

    def test_reserved_folder_symlink_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            mount = Path(td); original = mount / "other-data"; original.mkdir()
            (mount / "mutual-offsite-local").symlink_to(original, target_is_directory=True)
            selected = fs("/dev/fixture", td)
            with patch.object(m, "verify_fs", return_value=copy.deepcopy(selected)):
                with self.assertRaises(RuntimeError): m.volume_dir(selected, "local")
            self.assertEqual(list(original.iterdir()), [])

    def test_disk_menu_refresh_then_number_selects_uuid(self):
        node = {"name": "/dev/fixture1", "size": 1073741824, "fstype": "ext4", "uuid": "fixture-uuid", "mountpoints": ["/mnt/fixture"]}
        expected = fs("/dev/fixture", "/mnt/fixture")
        with patch.object(m, "disks", return_value=[node]) as listing, patch.object(m, "filesystem", return_value=expected), patch.object(m, "safe_path", side_effect=Path), patch("builtins.input", side_effect=["r", "1"]):
            self.assertEqual(m.pick_disk("fixture"), expected)
            self.assertEqual(listing.call_count, 2)

    def test_optional_disk_can_be_skipped(self):
        with patch.object(m, "disks", return_value=[]), patch("builtins.input", return_value="s"):
            self.assertIsNone(m.pick_disk("optional fixture"))

    def test_local_disable_repeat_enable_preserves_original_policies(self):
        with tempfile.TemporaryDirectory() as td:
            state = Path(td); (state / "config").mkdir()
            c = config(); c["state"] = td
            c["local"] = dict(fs("/dev/local", "/mnt/local"), path="/mnt/local/repository", enabled=True)
            before = m.new_config(c, "admin", "$2y$fixture")
            policies = copy.deepcopy(before["repos"][0]["checkPolicy"])
            m.save(state / "config/config.json", before)
            with patch.object(m, "ensure_idle"), patch.object(m, "refresh_guards"), patch.object(m, "verify_fs"):
                m.local(state, c, SimpleNamespace(action="disable"))
                m.local(state, c, SimpleNamespace(action="disable"))
                self.assertEqual(c["local"]["saved_policies"]["checkPolicy"], policies)
                m.local(state, c, SimpleNamespace(action="enable"))
            after = json.loads((state / "config/config.json").read_text())
            self.assertEqual(after["repos"][0]["checkPolicy"], policies)
            self.assertTrue(c["local"]["enabled"])
            self.assertEqual(after["plans"][0]["schedule"], {"disabled": True})

    def test_failed_remote_init_restores_gui_and_ssh_config(self):
        with tempfile.TemporaryDirectory() as td:
            state = Path(td); (state / "config").mkdir(); (state / "ssh").mkdir()
            c = config(); c["state"] = td
            original = json.dumps(m.new_config(c, "admin", "$2y$fixture"))
            (state / "config/config.json").write_text(original)
            (state / "ssh/config").write_text("original-ssh-config")
            (state / "ssh/known_hosts").write_text("original-hosts")
            args = SimpleNamespace(host="fixture.example.ts.net", user="backup-user", fingerprint="SHA256:fixture", port=2022,
                                   remote_path="/repo/repository", initialize_empty=True)
            values = ["pong", "fixture ssh-ed25519 fixture", "256 SHA256:fixture (ED25519)"]
            with patch.object(m, "ensure_idle"), patch.object(m, "output", side_effect=values), patch.object(m, "restic", side_effect=subprocess.CalledProcessError(1, "restic")):
                with self.assertRaises(subprocess.CalledProcessError): m.setup_send(state, c, args)
            self.assertEqual((state / "config/config.json").read_text(), original)
            self.assertEqual((state / "ssh/config").read_text(), "original-ssh-config")
            self.assertEqual((state / "ssh/known_hosts").read_text(), "original-hosts")

    def test_host_key_mismatch_does_not_change_config(self):
        with tempfile.TemporaryDirectory() as td:
            args = SimpleNamespace(host="fixture.example.ts.net", user="backup-user", fingerprint="SHA256:trusted", port=2022)
            with patch.object(m, "ensure_idle"), patch.object(m, "output", side_effect=["pong", "fixture ssh-ed25519 fixture", "256 SHA256:wrong (ED25519)"]):
                with self.assertRaisesRegex(RuntimeError, "FINGERPRINT MISMATCH"):
                    m.setup_send(Path(td), config(), args)
            self.assertEqual(list(Path(td).iterdir()), [])


class ConsistentDatabaseTests(unittest.TestCase):
    def test_sqlite_online_backup_includes_uncheckpointed_wal(self):
        with tempfile.TemporaryDirectory() as td:
            state = Path(td); (state / "dumps").mkdir()
            src = state / "original.sqlite"
            db = sqlite3.connect(src)
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("PRAGMA wal_autocheckpoint=0")
            db.execute("CREATE TABLE records (id integer primary key, value text)")
            db.executemany("INSERT INTO records(value) VALUES (?)", [("data",)] * 100)
            db.commit()
            self.assertTrue(Path(str(src) + "-wal").stat().st_size > 0)
            cfg = {"db_jobs": [{"type": "sqlite", "path": str(src), "name": "fixture"}]}
            m.dump_databases(state, cfg)
            restored = sqlite3.connect(state / "dumps/fixture.sqlite")
            self.assertEqual(restored.execute("SELECT count(*) FROM records").fetchone()[0], 100)
            self.assertEqual(restored.execute("PRAGMA integrity_check").fetchone()[0], "ok")
            self.assertTrue((state / "dumps/completed").exists())
            self.assertFalse((state / "dumps/failed").exists())
            restored.close(); db.close()

    def test_failed_dump_blocks_backups_and_keeps_last_export(self):
        with tempfile.TemporaryDirectory() as td:
            state = Path(td); (state / "dumps").mkdir()
            (state / "dumps/fixture.sqlite").write_bytes(b"old-good-export")
            cfg = {"db_jobs": [{"type": "sqlite", "path": str(state / "missing.db"), "name": "fixture"}]}
            with self.assertRaises(sqlite3.OperationalError): m.dump_databases(state, cfg)
            self.assertTrue((state / "dumps/failed").exists())
            self.assertEqual((state / "dumps/fixture.sqlite").read_bytes(), b"old-good-export")


if __name__ == "__main__":
    unittest.main(verbosity=2)
