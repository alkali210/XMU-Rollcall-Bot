import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import requests
from click.testing import CliRunner

from xmu_rollcall import cli, logging_config, updates
try:
    from tests._helpers import make_response
except ImportError:
    from _helpers import make_response


class UpdatesTests(unittest.TestCase):
    def test_version_key_normalizes_trailing_zeros_and_rejects_invalid(self):
        self.assertEqual(updates._version_key("v3.5.3.0"), updates._version_key("3.5.3"))
        self.assertGreater(updates._version_key("v3.5.4"), updates._version_key("3.5.3.0"))
        for bad in ("", "3.5.3-beta", "abc", "3..5"):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                updates._version_key(bad)

    def test_check_updates_available_up_to_date_and_error(self):
        session = Mock()
        session.__enter__, session.__exit__ = Mock(return_value=session), Mock(return_value=False)
        session.get.side_effect = [
            make_response({"base_commit": {"sha": "aaa111"}, "ahead_by": 2}),
            make_response({"tag_name": "v3.6.0", "html_url": "https://example.invalid/releases/v3.6.0"}),
            make_response({"sha": "bbb222"}),
        ]
        with patch.object(updates.requests, "Session", return_value=session):
            info = updates.check_updates("3.5.3.0")
        self.assertTrue(info.update_available)
        self.assertEqual((info.current_commit, info.commits_since_release, info.latest_version, info.latest_commit),
                         ("aaa111", 2, "3.6.0", "bbb222"))

        session.get.reset_mock()
        session.get.side_effect = [
            make_response({"base_commit": {"sha": "aaa111"}, "ahead_by": 0}),
            make_response({"tag_name": "v3.5.3", "html_url": "https://example.invalid/releases/v3.5.3"}),
        ]
        with patch.object(updates.requests, "Session", return_value=session):
            info = updates.check_updates("3.5.3.0")
        self.assertFalse(info.update_available)
        self.assertIsNone(info.latest_commit)
        self.assertEqual(session.get.call_count, 2)

        session.get.side_effect = requests.Timeout("offline")
        with patch.object(updates.requests, "Session", return_value=session), self.assertRaises(RuntimeError):
            updates.check_updates("3.5.3.0")

    def test_cli_check_command_formats_status_and_handles_failure(self):
        available = updates.UpdateInfo("aaa111", 3, "3.6.0", "bbb222", "https://example.invalid/r", True)
        with patch.object(cli, "setup_logging"), patch.object(cli, "check_updates", return_value=available):
            result = CliRunner().invoke(cli.cli, ["check"])
        self.assertEqual(result.exit_code, 0, result.output)
        for token in ("Update available!", "3.6.0", "bbb222", "3 commits"):
            self.assertIn(token, result.output)

        with patch.object(cli, "setup_logging"), patch.object(cli, "check_updates", side_effect=RuntimeError("boom")):
            result = CliRunner().invoke(cli.cli, ["check"])
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("boom", result.output)


class LoggingConfigTests(unittest.TestCase):
    def setUp(self):
        self.root = logging.getLogger()
        self.old_handlers = list(self.root.handlers)
        self.old_level = self.root.level
        self.addCleanup(self.restore_logging)

    def restore_logging(self):
        for handler in list(self.root.handlers):
            if handler not in self.old_handlers:
                handler.close()
        self.root.handlers = self.old_handlers
        self.root.setLevel(self.old_level)

    def test_strip_ansi_and_setup_logging_idempotent_handler(self):
        self.assertEqual(logging_config.strip_ansi("\x1b[92m[SUCCESS]\x1b[0m ok"), "[SUCCESS] ok")
        with tempfile.TemporaryDirectory() as directory:
            log_file = Path(directory) / "xmu_rollcall.log"
            logging_config.setup_logging(log_file=log_file, level=logging.INFO)
            logging_config.setup_logging(log_file=log_file, level=logging.INFO)
            own_handlers = [h for h in self.root.handlers if getattr(h, "_xmu_rollcall_handler", False)]
            self.assertEqual(len(own_handlers), 1)
            logging.getLogger("xmu_rollcall.test").info("\x1b[91mAlert\x1b[0m")
            own_handlers[0].flush()
            text = log_file.read_text(encoding="utf-8")
            self.assertIn("Alert", text)
            self.assertNotIn("\x1b[", text)
            own_handlers[0].close()
            self.root.handlers = self.old_handlers

    def test_log_level_resolution_cli_debug_and_preserve_across_reinit(self):
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop(logging_config.LOG_LEVEL_ENV, None)
            self.assertEqual(logging_config.resolve_log_level(), logging.INFO)
            os.environ[logging_config.LOG_LEVEL_ENV] = "debug"
            self.assertEqual(logging_config.resolve_log_level(), logging.DEBUG)
            os.environ[logging_config.LOG_LEVEL_ENV] = "not-a-level"
            self.assertEqual(logging_config.resolve_log_level(), logging.INFO)
            self.assertEqual(logging_config.resolve_log_level(debug=True), logging.DEBUG)

        with tempfile.TemporaryDirectory() as directory:
            log_file = Path(directory) / "xmu_rollcall.log"
            logging_config.setup_logging(log_file=log_file, debug=True)
            # Parameterless call (like monitor.start_monitor) must preserve DEBUG level.
            returned = logging_config.setup_logging()
            self.assertEqual(returned, log_file)
            self.assertEqual(self.root.level, logging.DEBUG)
            self.assertEqual(logging.getLogger("urllib3").level, logging.WARNING)
            logging.getLogger("xmu_rollcall.probe").debug("trace-line")
            own_handlers = [h for h in self.root.handlers if getattr(h, "_xmu_rollcall_handler", False)]
            own_handlers[0].flush()
            self.assertIn("trace-line", log_file.read_text(encoding="utf-8"))
            own_handlers[0].close()
            self.root.handlers = self.old_handlers

        available = updates.UpdateInfo("aaa111", 0, "3.5.3", None, "https://example.invalid/r", False)
        with patch.object(cli, "setup_logging") as setup_mock, \
             patch.object(cli, "check_updates", return_value=available):
            result = CliRunner().invoke(cli.cli, ["--debug", "check"])
        self.assertEqual(result.exit_code, 0, result.output)
        setup_mock.assert_called_once_with(debug=True)


if __name__ == "__main__":
    unittest.main()
