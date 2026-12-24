import io
import unittest
from contextlib import nullcontext
from unittest.mock import Mock, patch

import requests
from rich.console import Console

from xmu_rollcall import config, rollcall_handler as handler, tui, verify
try:
    from tests._helpers import rollcall
except ImportError:
    from _helpers import rollcall


class AttendanceAndWaitingTests(unittest.TestCase):
    def test_attendance_extraction_counts_confirmed_status_and_fails_closed(self):
        session = Mock()
        session.get.return_value.status_code = 200
        session.get.return_value.json.return_value = {"data": {"student_rollcalls": [
            {"rollcall_status": "on_call_fine", "status": "on_call"}, {"status": "on_call"}, {"rollcall_status": "absent"},
        ]}}
        self.assertEqual(handler._fetch_attendance(session, 42), (1, 3))

        for payload in ({}, {"student_rollcalls": []}, {"student_rollcalls": [None]}, {"student_rollcalls": "invalid"}):
            with self.subTest(payload=payload):
                session.get.return_value.json.return_value = payload
                self.assertIsNone(handler._fetch_attendance(session, 42))

    def test_percentage_boundaries_and_polling_wait(self):
        payload = {
            "status": "finished", "is_number": True, "is_radar": False,
            "student_rollcalls": [{"status": "on_call", "rollcall_status": "on_call_fine"} for _ in range(55)]
            + [{"status": "absent", "rollcall_status": "absent"} for _ in range(4)],
        }
        session = Mock()
        session.get.return_value.status_code = 200
        session.get.return_value.json.return_value = payload
        self.assertEqual(handler._fetch_attendance(session, 42), (55, 59))

        for percentage, reached, target in [("20%", True, 12), ("93%", True, 55), ("94%", False, 56), ("100%", False, 59)]:
            with self.subTest(percentage=percentage), patch.object(
                handler.time, "sleep", side_effect=InterruptedError("still waiting")
            ) as sleep, patch.object(handler.tui, "log_and_print") as output:
                if reached:
                    handler.wait_for_classmates(session, 42, {"wait_before_answer": percentage})
                    sleep.assert_not_called()
                else:
                    with self.assertRaises(InterruptedError):
                        handler.wait_for_classmates(session, 42, {"wait_before_answer": percentage})
                self.assertTrue(any(f"({target} students)" in str(call) for call in output.call_args_list))

        with patch.object(handler, "_fetch_attendance", return_value=(7, 100)), patch.object(
            handler.time, "sleep", side_effect=AssertionError("Should submit at exactly 7%")
        ), patch.object(handler.tui, "log_and_print"):
            self.assertTrue(handler.wait_for_classmates(Mock(), 42, {"wait_before_answer": "7%"}))

        for wait_value, sequence in (("20%", [(1, 6), (2, 6)]), ("50%", [None, (5, 10)])):
            with self.subTest(wait_value=wait_value), patch.object(
                handler, "_fetch_attendance", side_effect=sequence
            ) as fetch, patch.object(handler.time, "sleep") as sleep, patch.object(handler.tui, "log_and_print"):
                self.assertTrue(handler.wait_for_classmates(Mock(), 42, {"wait_before_answer": wait_value}))
            self.assertEqual(fetch.call_count, 2)
            sleep.assert_called_once_with(handler.WAIT_POLL_INTERVAL)

    def test_count_and_disabled_modes(self):
        with patch.object(handler.time, "monotonic") as clock, patch.object(
            handler, "_fetch_attendance", side_effect=[(2, 100), (3, 100)]
        ) as fetch, patch.object(handler.time, "sleep") as sleep, patch.object(handler.tui, "log_and_print"):
            self.assertTrue(handler.wait_for_classmates(Mock(), 42, {"wait_before_answer": False}))
            clock.assert_not_called()
            fetch.assert_not_called()
            sleep.assert_not_called()
            clock.return_value = 1000.0
            self.assertTrue(handler.wait_for_classmates(Mock(), 42, {"wait_before_answer": 3}))
            self.assertEqual(fetch.call_count, 2)

    def test_timeout_returns_to_monitor_without_submission(self):
        for attendance in ((1, 20), None):
            with self.subTest(attendance=attendance):
                now, sleeps = [1000.0], []

                def sleep(seconds):
                    sleeps.append(seconds)
                    if len(sleeps) > 60:
                        raise AssertionError("Still waiting after five minutes")
                    now[0] += seconds

                session, push = Mock(), Mock()
                push.is_discarded.return_value, push.get_code.return_value = False, "0026"
                with patch.object(handler, "get_rollcall_settings", return_value={"wait_before_answer": 10}), \
                     patch.object(handler, "_fetch_attendance", return_value=attendance) as fetch, \
                     patch.object(handler.time, "monotonic", side_effect=lambda: now[0]), \
                     patch.object(handler.time, "sleep", side_effect=sleep), \
                     patch.object(tui, "log_and_print") as output, patch.object(tui, "update_rollcall") as update:
                    result = handler.process_rollcalls({"rollcalls": [rollcall()]}, session, number_push=push)
                self.assertEqual((result, now[0], sleeps, fetch.call_count), ({"rollcalls": []}, 1300, [5] * 60, 60))
                session.put.assert_not_called()
                update.assert_called_with(state="timeout")
                self.assertFalse(any("Answering failed." in str(call) for call in output.call_args_list))

    def test_timeout_boundaries_during_fetch_and_final_sleep(self):
        now = [1000.0]

        def slow_fetch(*args):
            now[0] += 300
            return (20, 20)

        with patch.object(handler.time, "monotonic", side_effect=lambda: now[0]), \
             patch.object(handler, "_fetch_attendance", side_effect=slow_fetch), \
             patch.object(handler.time, "sleep") as sleep, patch.object(tui, "log_and_print"):
            self.assertFalse(handler.wait_for_classmates(Mock(), 42, {"wait_before_answer": "50%"}))
        sleep.assert_not_called()

        now = [1000.0]

        def near_timeout_fetch(*args):
            now[0] += 299
            return (0, 20)

        def advance_sleep(seconds):
            now[0] += seconds

        with patch.object(handler.time, "monotonic", side_effect=lambda: now[0]), \
             patch.object(handler, "_fetch_attendance", side_effect=near_timeout_fetch) as fetch, \
             patch.object(handler.time, "sleep", side_effect=advance_sleep) as pause, patch.object(tui, "log_and_print"):
            self.assertFalse(handler.wait_for_classmates(Mock(), 42, {"wait_before_answer": 10}))
        fetch.assert_called_once()
        pause.assert_called_once_with(1)


class RollcallActivityTests(unittest.TestCase):
    def setUp(self):
        self.output = io.StringIO()
        self.console_patch = patch.object(tui, "console", Console(file=self.output, width=100))
        self.console_patch.start()
        self.addCleanup(self.console_patch.stop)

    def fake_push(self, code="0026"):
        push = Mock()
        push.is_discarded.return_value, push.get_code.return_value = False, code
        return push

    def test_number_wait_and_confirmation_use_real_data_without_plain_output(self):
        session = Mock(headers={})
        session.put.return_value.status_code = 200
        snapshots = []
        with tui.rollcall_activity("同学", "1m", 12, 10) as view:
            update = view.update

            def capture(**changes):
                update(**changes)
                snapshots.append(dict(view.data))

            with patch.object(view, "update", side_effect=capture), \
                 patch.object(handler, "get_rollcall_settings", return_value={"wait_before_answer": "30%"}), \
                 patch.object(handler, "_fetch_attendance", side_effect=[None, (7, 60), (18, 60)]), \
                 patch.object(handler.time, "sleep"), patch("builtins.print") as plain:
                result = handler.process_rollcalls({"rollcalls": [rollcall()]}, session, number_push=self.fake_push())
                plain.assert_not_called()
        self.assertEqual((len(result["rollcalls"]), session.put.call_args.kwargs["json"]["numberCode"]), (1, "0026"))
        self.assertTrue(any(s["state"] == "waiting" and s["signed"] is None for s in snapshots))
        self.assertTrue(any(s["signed"] == 7 and s["target"] == 18 for s in snapshots))
        self.assertTrue(any(s["state"] == "submitting" for s in snapshots))
        self.assertEqual(snapshots[-1]["state"], "success")
        self.assertIn("0026", self.output.getvalue())
        self.assertFalse(tui.rollcall_output_active())

    def test_skip_shortcut_submits_current_code_without_reaching_target(self):
        for target in (10, "50%"):
            for attendance in ((0, 20), None):
                with self.subTest(target=target, attendance=attendance):
                    session = Mock(headers={})
                    session.put.return_value.status_code = 200
                    wait = Mock(side_effect=[False, True])
                    with patch.object(handler, "get_rollcall_settings", return_value={"wait_before_answer": target}), \
                         patch.object(handler, "_fetch_attendance", return_value=attendance), \
                         patch.object(tui, "submission_shortcut", return_value=nullcontext(wait)), \
                         patch.object(tui, "log_and_print"), patch.object(verify.time, "sleep"):
                        data = {"rollcalls": [rollcall()]}
                        self.assertEqual(handler.process_rollcalls(data, session, number_push=self.fake_push()), data)
                    session.put.assert_called_once()
                    self.assertEqual(session.put.call_args.kwargs["json"]["numberCode"], "0026")

    def test_batch_results_and_branch_outcomes(self):
        calls = [rollcall(status="on_call_fine"), rollcall(is_radar=True), rollcall(is_number=False)]
        session = Mock()
        with tui.rollcall_activity("同学", "1m", 12, 10) as view, \
             patch.object(handler, "get_rollcall_settings", return_value={"wait_before_answer": False}), \
             patch.object(handler.time, "sleep") as sleep, patch.object(handler, "answer_radar", return_value=True):
            result = handler.process_rollcalls({"rollcalls": calls}, session)
            self.assertEqual((view.data["state"], len(view.results)), ("unsupported", 2))
            self.assertIn("already", view.results[0].plain)
            self.assertIn("success", view.results[1].plain)
            self.assertIsNone(view.data["number_code"])
        session.get.assert_not_called()
        session.put.assert_not_called()
        self.assertEqual((sleep.call_args_list, result), ([unittest.mock.call(300)], {"rollcalls": []}))

    def test_radar_waits_once_before_list_and_manual_submissions(self):
        for wait_setting in (3, "30%"):
            with self.subTest(wait_setting=wait_setting):
                events, session = [], Mock()

                def attendance(*args, **kwargs):
                    signed = len(events) + 1
                    events.append(f"attendance:{signed}")
                    return Mock(status_code=200, json=lambda: {
                        "student_rollcalls": [{"rollcall_status": "on_call_fine" if n < signed else "absent"} for n in range(10)]
                    })

                def submit(*args, **kwargs):
                    events.append(f"submit:{kwargs['json']['latitude']}")
                    return Mock(status_code=200 if kwargs["json"]["latitude"] == 26 else 400)

                session.get.side_effect, session.put.side_effect = attendance, submit
                locations = [{"latitude": n, "longitude": 118, "remark": ""} for n in (24, 25)]
                with tui.rollcall_activity("同学", "1m", 12, 10) as view, \
                     patch.object(config, "load_radar_locations", return_value=locations), \
                     patch.object(tui, "submission_shortcut", return_value=nullcontext(lambda seconds: False)), \
                     patch.object(tui, "prompt", return_value="26 118"), patch.object(tui, "echo"):
                    result = handler.process_rollcalls(
                        {"rollcalls": [rollcall(is_radar=True, is_number=False)]}, session,
                        {"rollcall_settings": {"wait_before_answer": wait_setting}},
                    )
                    self.assertEqual(view.data["state"], "success")
                    self.assertIsNone(view.data["number_code"])
                self.assertEqual(events, ["attendance:1", "attendance:2", "attendance:3", "submit:24", "submit:25", "submit:26.0"])
                self.assertEqual(len(result["rollcalls"]), 1)

    def test_radar_wait_timeout_does_not_submit_or_prompt(self):
        session = Mock()
        with tui.rollcall_activity("同学", "1m", 12, 10) as view, patch.object(handler, "WAIT_TIMEOUT", 0), \
             patch.object(tui, "prompt") as prompt:
            result = handler.process_rollcalls(
                {"rollcalls": [rollcall(is_radar=True)]}, session, {"rollcall_settings": {"wait_before_answer": 3}},
            )
            self.assertEqual(view.data["state"], "timeout")
        self.assertEqual(result, {"rollcalls": []})
        session.put.assert_not_called()
        prompt.assert_not_called()

    def test_radar_skip_wait_and_disabled_wait_submit_without_threshold(self):
        for wait_setting in (False, 3):
            with self.subTest(wait_setting=wait_setting):
                session = Mock()
                session.get.return_value.status_code = 200
                session.get.return_value.json.return_value = {"student_rollcalls": [{"rollcall_status": "absent"} for _ in range(10)]}
                session.put.return_value.status_code = 200
                with tui.rollcall_activity("同学", "1m", 12, 10) as view, \
                     patch.object(config, "load_radar_locations", return_value=[{"latitude": 24, "longitude": 118, "remark": ""}]), \
                     patch.object(tui, "submission_shortcut", return_value=nullcontext(lambda seconds: True)):
                    handler.process_rollcalls(
                        {"rollcalls": [rollcall(is_radar=True)]}, session, {"rollcall_settings": {"wait_before_answer": wait_setting}},
                    )
                    self.assertEqual(view.data["state"], "success")
                session.put.assert_called_once()
                self.assertEqual(session.get.call_count, 0 if wait_setting is False else 1)

    def test_error_and_interrupt_restore_output_and_propagate(self):
        for error, state in [(requests.Timeout("offline"), "failed"), (KeyboardInterrupt(), "interrupted")]:
            with self.subTest(state=state):
                with self.assertRaises(type(error)):
                    with tui.rollcall_activity("同学", "1m", 12, 10) as view:
                        view.update(rollcall=rollcall(), index=1, count=1)
                        raise error
                self.assertEqual(view.data["state"], state)
                self.assertFalse(tui.rollcall_output_active())
        with patch("builtins.print") as plain:
            tui.log_and_print("Restored")
            plain.assert_called_once_with("Restored")


if __name__ == "__main__":
    unittest.main()
