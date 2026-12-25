import io
import unittest
from unittest.mock import Mock, patch

import click
from click.testing import CliRunner
from rich.console import Console

from xmu_rollcall import tui
from xmu_rollcall.cli import cli
try:
    from tests._helpers import render_at_width, rollcall
except ImportError:
    from _helpers import render_at_width, rollcall


class TerminalTests(unittest.TestCase):
    def invoke(self, args=(), input=""):
        with patch("xmu_rollcall.cli.setup_logging"), patch("xmu_rollcall.cli.load_config", return_value={}):
            return CliRunner().invoke(cli, args, input=input)

    def test_menu_retries_invalid_choice_and_exits_on_eof(self):
        result = self.invoke(input="invalid\n")
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertIn("is not one of", result.output)
        self.assertIn("Goodbye", result.output)

    def test_all_menu_commands_return_after_system_exit(self):
        for choice, command in [("1", "config"), ("switch", "switch"), ("3", "start"), ("refresh", "refresh")]:
            with self.subTest(command=command), patch.object(cli.commands[command], "callback", side_effect=SystemExit(1)) as callback:
                result = self.invoke(input=f"{choice}\n")
                self.assertEqual(result.exit_code, 0, result.output)
                callback.assert_called_once()
                self.assertEqual(result.output.count("Welcome back"), 2)

    def test_config_returns_to_launcher(self):
        result = self.invoke(input="config\n")
        self.assertEqual(result.exit_code, 0, result.output)
        for text in ("Configuration", "Configuration file:", "Ctrl+C to return"):
            self.assertIn(text, result.output)
        self.assertNotIn("Return / quit", result.output)
        self.assertEqual(result.output.count("Welcome back"), 2)

    def test_direct_commands_skip_launcher(self):
        for args, expected_code in ((["--help"], 0), (["start"], 1)):
            with self.subTest(args=args):
                result = self.invoke(args)
                self.assertEqual(result.exit_code, expected_code)
                self.assertNotIn("Welcome back", result.output)

    def test_direct_config_exits_cleanly_on_eof(self):
        for user_input in ("", "invalid\n", "n\n", "i\n"):
            with self.subTest(input=user_input):
                result = self.invoke(["config"], input=user_input)
                self.assertEqual(result.exit_code, 0, result.output)
                self.assertNotIn("Aborted!", result.output)
                self.assertNotIn("Welcome back", result.output)

    def test_config_interrupt_exits_or_returns_to_launcher(self):
        for interruption in (click.Abort, KeyboardInterrupt):
            for nested in (False, True):
                for args in (["config"], []):
                    with self.subTest(interruption=interruption, nested=nested, args=args):
                        prompts = ([] if args else ["config"]) + (["i"] if nested else []) + [interruption()] + ([] if args else [click.Abort()])
                        with patch.object(tui, "prompt", side_effect=prompts):
                            result = self.invoke(args)
                        self.assertEqual(result.exit_code, 0, result.output)
                        self.assertNotIn("Aborted!", result.output)
                        self.assertEqual(result.output.count("Welcome back"), 0 if args else 2)

    def test_stopping_monitor_exits_launcher(self):
        for interruption in (SystemExit(0), KeyboardInterrupt()):
            with self.subTest(interruption=interruption), \
                 patch("xmu_rollcall.cli.is_config_complete", return_value=True), \
                 patch("xmu_rollcall.cli.get_current_account", return_value={"name": "Test"}), \
                 patch("xmu_rollcall.cli.start_monitor", side_effect=interruption):
                result = self.invoke(input="start\n")
                self.assertEqual(result.exit_code, 0, result.output)
                self.assertEqual(result.output.count("Welcome back"), 1)
                self.assertNotIn("q / exit", result.output)

    def test_monitor_greeting_uses_local_time(self):
        for hour, greeting in [(4, "Good evening"), (5, "Good morning"), (11, "Good morning"),
                               (12, "Good afternoon"), (17, "Good afternoon"), (18, "Good evening")]:
            with self.subTest(hour=hour), patch.object(tui.time, "localtime", return_value=Mock(tm_hour=hour)):
                output = io.StringIO()
                console = Console(file=output, width=100)
                with patch.object(tui, "console", console):
                    console.print(tui.dashboard("Test", "12:00", "1m", 1, 10))
                self.assertIn(f"{greeting}, Test!", output.getvalue())

    def test_layout_width_and_literal_names(self):
        push_statuses = [
            ({"namespace_connected": True, "stage": "observing"}, "Number push: Observing"),
            ({"namespace_connected": False, "auth_refresh_required": True}, "Number push: Auth required"),
            ({"namespace_connected": False, "stage": "network_backoff", "retry_seconds": 30}, "Number push: Retry in 30s"),
            ({"namespace_connected": False, "stage": "connecting_socket"}, "Number push: Connecting"),
        ]
        for width in (40, 80, 120):
            with self.subTest(view="home_and_dashboard", width=width):
                text = render_at_width(self, width, lambda c: (
                    tui.home({"name": "同学[red]"}, 1),
                    c.print(tui.dashboard("同学[red]", "2026-09-05 12:00:00", "1m", 6, 10)),
                ))
                for token in ("╭", "╯", "同学[red]"):
                    self.assertIn(token, text)
            for push_status, expected in push_statuses:
                with self.subTest(view="push_status", width=width, expected=expected):
                    text = render_at_width(self, width, lambda c, ps=push_status: c.print(
                        tui.dashboard("同学", "2026-12-23 12:00:00", "1m", 1, 60, push_status=ps)
                    ))
                    self.assertIn(expected, text)
            for state in ("detected", "waiting", "timeout", "submitting", "success", "failed", "already", "unsupported"):
                with self.subTest(view="rollcall_view", width=width, state=state):
                    def render_rollcall(c, st=state):
                        view = tui.RollcallView("同学[red]", "1m", 12, 10)
                        view.live = Mock()
                        view.update(rollcall=rollcall(), index=1, count=1)
                        view.update(state=st, number_code="0026", signed=7, total=60, target=18, target_label="30% (18 students)")
                        c.print(view.render())
                    self.assertIn("高等数学[red]", render_at_width(self, width, render_rollcall))

    def test_windows_ctrl_p_and_other_keys(self):
        for sequence in ("\x10", "\t", "p", "P", "\x1b[Z", "\x00\x0f", "\x00\x10", "\xe0\x10", "\x00\x48"):
            with self.subTest(sequence=repr(sequence)):
                keys, console = list(sequence), Mock()
                console.kbhit.side_effect = lambda: len(keys) == len(sequence) if sequence[0] in ("\x00", "\xe0") else bool(keys)
                console.getwch.side_effect = lambda: keys.pop(0)
                with patch.object(tui.sys.stdin, "isatty", return_value=True), patch.object(tui.os, "name", "nt"), \
                     patch.dict("sys.modules", msvcrt=console):
                    with tui.submission_shortcut() as wait:
                        self.assertEqual(wait(0), sequence == "\x10")
                        self.assertFalse(wait(0))

    def test_ctrl_c_still_interrupts(self):
        console = Mock()
        console.kbhit.return_value, console.getwch.return_value = True, "\x03"
        with patch.object(tui.sys.stdin, "isatty", return_value=True), patch.object(tui.os, "name", "nt"), \
             patch.dict("sys.modules", msvcrt=console):
            with tui.submission_shortcut() as wait:
                with self.assertRaises(KeyboardInterrupt):
                    wait(5)

    def test_unix_shortcut_handles_ctrl_p_ctrl_c_and_restores_termios(self):
        for raw_byte, expected in ((b"\x10", True), (b"x", False), (b"\x03", KeyboardInterrupt)):
            with self.subTest(raw_byte=raw_byte):
                fake_termios = Mock(TCSADRAIN=1)
                fake_termios.tcgetattr.return_value = ["saved-attrs"]
                fake_tty = Mock()
                fake_select = Mock()
                pending = [raw_byte]
                fake_select.select.side_effect = lambda r, w, x, t: (r if pending else [], [], [])
                with patch.object(tui.sys.stdin, "isatty", return_value=True), \
                     patch.object(tui.sys.stdin, "fileno", return_value=0), \
                     patch.object(tui.os, "name", "posix"), \
                     patch.object(tui.os, "read", side_effect=lambda fd, n: pending.pop(0)), \
                     patch.dict("sys.modules", termios=fake_termios, tty=fake_tty, select=fake_select):
                    if expected is KeyboardInterrupt:
                        with self.assertRaises(KeyboardInterrupt):
                            with tui.submission_shortcut() as wait:
                                wait(0)
                    else:
                        with tui.submission_shortcut() as wait:
                            self.assertEqual(wait(0), expected)
                fake_tty.setcbreak.assert_called_once_with(0)
                fake_termios.tcsetattr.assert_called_once_with(0, fake_termios.TCSADRAIN, ["saved-attrs"])


if __name__ == "__main__":
    unittest.main()
