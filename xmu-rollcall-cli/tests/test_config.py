import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from click.testing import CliRunner
from xmu_rollcall import config, monitor, secure_store
from xmu_rollcall.cli import cli


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.old_paths = secure_store._paths()
        self.patches = [
            patch.object(config, "CONFIG_DIR", self.directory),
            patch.object(config, "CONFIG_FILE", self.directory / "config.json"),
        ]
        for item in self.patches:
            item.start()
        secure_store.configure(self.directory)
        self.addCleanup(self.cleanup)

    def cleanup(self):
        for item in self.patches:
            item.stop()
        secure_store.configure(self.old_paths[0])
        self.temp.cleanup()

    def seed(self, legacy=False):
        secure_store.upsert_account({"id": 1, "name": "Test", "username": "student", "password": "secret"})
        secure_store.save_session(1, {"token": "session-secret"})
        if legacy:
            with secure_store._connect() as conn:
                conn.execute("ALTER TABLE accounts ADD COLUMN rollcall_settings TEXT NOT NULL DEFAULT '{}'")
                conn.execute("UPDATE accounts SET rollcall_settings = ?", (json.dumps({"wait_before_answer": 7}),))

    def test_migration_preserves_secrets_and_session(self):
        self.seed(legacy=True)
        loaded = config.load_config()
        self.assertEqual(loaded["accounts"][0]["rollcall_settings"]["wait_before_answer"], 7)
        public = json.loads(config.CONFIG_FILE.read_text())
        self.assertEqual(public["accounts"], [{"id": 1, "rollcall_settings": {"wait_before_answer": 7}}])
        self.assertNotIn("secret", config.CONFIG_FILE.read_text())
        self.assertEqual(secure_store.list_accounts()[0]["rollcall_settings"], {})
        self.assertEqual(secure_store.load_session(1), {"token": "session-secret"})
        self.assertEqual(config.load_config(), loaded)

    def test_manual_settings_override_database(self):
        self.seed(legacy=True)
        config.CONFIG_FILE.write_text(json.dumps({
            "interval": 15, "current_account_id": 1,
            "accounts": [{"id": 1, "rollcall_settings": {"wait_before_answer": False}}],
        }))
        loaded = config.load_config()
        self.assertIs(loaded["accounts"][0]["rollcall_settings"]["wait_before_answer"], False)
        self.assertEqual(config.get_interval(loaded), 15)

    def test_failed_json_write_keeps_legacy_settings(self):
        self.seed(legacy=True)
        with patch.object(config.os, "replace", side_effect=OSError("disk error")):
            with self.assertRaises(OSError):
                config.load_config()
        self.assertEqual(secure_store.list_accounts()[0]["rollcall_settings"]["wait_before_answer"], 7)

    def test_broken_json_is_not_overwritten(self):
        self.seed(legacy=True)
        config.CONFIG_FILE.write_text("{broken")
        with self.assertRaises(RuntimeError):
            config.load_config()
        self.assertEqual(config.CONFIG_FILE.read_text(), "{broken")

    def test_settings_follow_account_after_deletion(self):
        self.seed()
        loaded = config.load_config()
        config.add_account(loaded, "second", "password2", "Second")
        config.set_rollcall_settings(loaded["accounts"][1], {"wait_before_answer": 9})
        config.save_config(loaded)
        config.delete_account(loaded, 1)
        config.save_config(loaded)
        reloaded = config.load_config()
        self.assertEqual(reloaded["accounts"][0]["username"], "second")
        self.assertEqual(reloaded["accounts"][0]["rollcall_settings"]["wait_before_answer"], 9)
        self.assertEqual(len(json.loads(config.CONFIG_FILE.read_text())["accounts"]), 1)

    def test_start_id_matches_switch_then_start_and_persists(self):
        self.seed()
        loaded = config.load_config()
        config.add_account(loaded, "second", "password2", "Second")
        config.set_rollcall_settings(loaded["accounts"][1], {"wait_before_answer": 9})
        config.save_config(loaded)
        observed = []

        with patch("xmu_rollcall.cli.setup_logging"), patch(
            "xmu_rollcall.cli.start_monitor", side_effect=lambda acct: observed.append((acct, config.load_config()))
        ):
            runner = CliRunner()
            self.assertEqual(runner.invoke(cli, ["switch"], input="2\n").exit_code, 0)
            self.assertEqual(runner.invoke(cli, ["start"]).exit_code, 0)
            loaded = config.load_config()
            config.set_current_account(loaded, 1)
            config.save_config(loaded)
            direct = runner.invoke(cli, ["start", "--id", "2"])
            self.assertEqual(direct.exit_code, 0, direct.output)
            self.assertEqual(observed[1], observed[0])
            self.assertEqual((observed[1][0]["id"], observed[1][1]["current_account_id"]), (2, 2))
            self.assertEqual(runner.invoke(cli, ["start"]).exit_code, 0)
            self.assertEqual(observed[2], observed[1])

    def test_start_invalid_id_preserves_current_account(self):
        self.seed()
        before = config.load_config()
        with patch("xmu_rollcall.cli.setup_logging"), patch("xmu_rollcall.cli.start_monitor") as start_monitor:
            for account_id in ("99", "0", "-1", "invalid"):
                with self.subTest(account_id=account_id):
                    result = CliRunner().invoke(cli, ["start", "--id", account_id])
                    self.assertNotEqual(result.exit_code, 0)
                    self.assertEqual(config.load_config(), before)
            start_monitor.assert_not_called()

    def test_interval_menu_validates_and_persists(self):
        with patch("xmu_rollcall.cli.setup_logging"):
            result = CliRunner().invoke(cli, ["config"], input="i\n0\n-2\nnan\ninf\n2.5\n")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(config.load_config()["interval"], 2.5)

    def test_monitor_retry_default_menu_persistence_and_loader(self):
        self.assertIs(config.load_config()["disable_monitor_retry"], False)
        for expected in (True, False):
            with patch("xmu_rollcall.cli.setup_logging"):
                result = CliRunner().invoke(cli, ["config"], input="r\n")
            self.assertEqual(result.exit_code, 0, result.output)
            self.assertIs(config.load_config()["disable_monitor_retry"], expected)
            self.assertIs(json.loads(config.CONFIG_FILE.read_text())["disable_monitor_retry"], expected)
            self.assertEqual(monitor._load_monitor_settings(), (60, expected))

    def test_wait_menu_saves_count_and_percentage_without_touching_secrets(self):
        self.seed()
        for raw, expected, output_hint in (("4", 4, None), ("20%", "20.0%", "20.0% of students")):
            with self.subTest(raw=raw), patch("xmu_rollcall.cli.setup_logging"):
                result = CliRunner().invoke(cli, ["config"], input=f"s\n1\n{raw}\n")
            self.assertEqual(result.exit_code, 0, result.output)
            self.assertEqual(config.load_config()["accounts"][0]["rollcall_settings"]["wait_before_answer"], expected)
            if output_hint:
                self.assertIn(output_hint, result.output)
            self.assertEqual(secure_store.list_accounts()[0]["rollcall_settings"], {})
            self.assertEqual(secure_store.load_session(1), {"token": "session-secret"})

    def test_config_normalization_and_invalid_defaults(self):
        for value in (None, True, 0, -1, "bad", "nan", "inf"):
            self.assertEqual(config.get_interval({"interval": value}), 60)
        for value in (None, "true", "false", 1, [], {}):
            self.assertIs(config.get_disable_monitor_retry({"disable_monitor_retry": value}), False)
        for value in ("20%", " 12.5% ", "100%"):
            self.assertTrue(config.normalize_rollcall_settings({"wait_before_answer": value})["wait_before_answer"].endswith("%"))
        for value in ("0%", "-1%", "101%", "nan%", "inf%", "invalid%"):
            self.assertIs(config.normalize_rollcall_settings({"wait_before_answer": value})["wait_before_answer"], False)


class SecureStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.directory = Path(self.temp.name)
        self.old_paths = secure_store._paths()
        secure_store.configure(self.directory)
        self.addCleanup(self.cleanup)

    def cleanup(self):
        secure_store.configure(self.old_paths[0])
        self.temp.cleanup()

    def test_encryption_roundtrip_master_key_and_session_lifecycle(self):
        with patch.dict(os.environ, {"XMU_ROLLCALL_MASTER_KEY": "unit-test-master-key"}, clear=False):
            secure_store.upsert_account({"id": 1, "name": "Alice", "username": "u1", "password": "p1"})
            self.assertFalse(secure_store.has_session(1))
            secure_store.save_session(1, {"sid": "cookie-1"})
            self.assertTrue(secure_store.has_session(1))
            self.assertEqual(secure_store.load_session(1), {"sid": "cookie-1"})
            self.assertFalse((self.directory / "secret.key").exists())

            # Different master key cannot decrypt stored secrets or session.
            with patch.dict(os.environ, {"XMU_ROLLCALL_MASTER_KEY": "wrong-key"}, clear=False):
                self.assertIsNone(secure_store.load_session(1))
                self.assertEqual(secure_store.list_accounts()[0]["password"], "")

            secure_store.delete_session(1)
            self.assertFalse(secure_store.has_session(1))
            self.assertIsNone(secure_store.load_session(1))

    def test_replace_accounts_drops_session_on_username_change_and_corrupt_key_rotates(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("XMU_ROLLCALL_MASTER_KEY", None)
            (self.directory / "secret.key").write_bytes(b"not-a-valid-32-byte-key")
            secure_store.upsert_account({"id": 1, "name": "Alice", "username": "u1", "password": "p1"})
            secure_store.save_session(1, {"sid": "c1"})
            self.assertEqual(secure_store.load_session(1), {"sid": "c1"})

            # Keeping username preserves session; changing username clears stale session.
            secure_store.replace_accounts([{"id": 1, "name": "Alice Renamed", "username": "u1", "password": "p1"}])
            self.assertEqual(secure_store.load_session(1), {"sid": "c1"})
            secure_store.replace_accounts([{"id": 1, "name": "Bob", "username": "u2", "password": "p2"}])
            self.assertIsNone(secure_store.load_session(1))
            self.assertEqual(secure_store.list_accounts()[0]["username"], "u2")


if __name__ == "__main__":
    unittest.main()
