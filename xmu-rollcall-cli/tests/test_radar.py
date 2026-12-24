import json
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import Mock, patch

import requests
from click.testing import CliRunner

from xmu_rollcall import cli, config, radar
try:
    from tests._helpers import make_response
except ImportError:
    from _helpers import make_response


class RadarCliTests(unittest.TestCase):
    def invoke(self, args, rows=None, status=200, saved=True):
        cfg = {"current_account_id": 3, "accounts": [{"id": 3}, {"id": 4}]}
        session = Mock()
        session.__enter__, session.__exit__ = Mock(return_value=session), Mock(return_value=False)
        session.get.return_value.status_code = 200
        session.get.return_value.json.return_value = {"rollcalls": rows or []}
        session.put.return_value.status_code = status
        session.put.return_value.headers = {"Content-Type": "application/json"}
        session.put.return_value.json.return_value = {"status": "on_call_fine"}
        with ExitStack() as stack:
            stack.enter_context(patch.object(cli, "setup_logging"))
            stack.enter_context(patch.object(cli, "load_config", return_value=cfg))
            load = stack.enter_context(patch.object(cli, "load_session", return_value=saved))
            stack.enter_context(patch.object(cli.requests, "Session", return_value=session))
            logger = stack.enter_context(patch.object(cli, "logger"))
            result = CliRunner().invoke(cli.cli, ["radar", *args])
        return result, session, load, logger

    def test_coordinate_forms_and_account_selection(self):
        for coordinates in (["24.1234", "118.5678"], ["--latitude", "24.1234", "--longitude", "118.5678"]):
            for account in ([], ["--account-id", "4"]):
                with self.subTest(coordinates=coordinates, account=account):
                    result, session, load, _ = self.invoke([*coordinates, *account, "--rollcall-id", "42"])
                    self.assertEqual(result.exit_code, 0, result.output)
                    output = json.loads(result.output)
                    self.assertEqual((output["account_id"], output["rollcall_id"]), (4 if account else 3, 42))
                    self.assertEqual((output["latitude"], output["longitude"]), (24.1234, 118.5678))
                    load.assert_called_once_with(session, output["account_id"])
                    session.get.assert_not_called()

    def test_query_selects_only_pending_radar(self):
        rows = [
            {"rollcall_id": 1, "is_radar": False}, {"rollcall_id": 2, "is_radar": True, "is_expired": True},
            {"rollcall_id": 3, "is_radar": True, "status": "on_call_fine"},
            {"rollcall_id": 42, "is_radar": True, "status": "absent"},
        ]
        result, _, _, _ = self.invoke(["24", "118"], rows)
        self.assertEqual(result.exit_code, 0, result.output)
        self.assertEqual(json.loads(result.output)["rollcall_id"], 42)

    def test_no_or_ambiguous_rollcall_fails_without_submission_and_logs(self):
        for rows, message in [([], "No pending radar"), ([{"is_radar": True, "rollcall_id": i} for i in (1, 2)], "Multiple pending")]:
            result, session, _, logger = self.invoke(["24", "118"], rows)
            self.assertNotEqual(result.exit_code, 0)
            self.assertIn(message, result.output)
            session.put.assert_not_called()
            logger.exception.assert_called_once()

    def test_missing_invalid_or_conflicting_coordinates_do_not_submit(self):
        for args in ([], ["24"], ["nan", "118"], ["91", "118"], ["24", "181"],
                     ["--latitude", "24"], ["--latitude", "24", "--longitude", "118", "24", "118"]):
            with self.subTest(args=args):
                result, session, _, _ = self.invoke(args)
                self.assertNotEqual(result.exit_code, 0)
                session.put.assert_not_called()

    def test_missing_session_and_rejected_submission_fail(self):
        result, session, _, logger = self.invoke(["24", "118", "--rollcall-id", "42"], saved=False)
        self.assertNotEqual(result.exit_code, 0)
        session.put.assert_not_called()
        logger.exception.assert_called_once()
        result, _, _, logger = self.invoke(["24", "118", "--rollcall-id", "42"], status=403)
        self.assertNotEqual(result.exit_code, 0)
        self.assertIn("HTTP 403", result.output)
        logger.exception.assert_called_once()


class RadarLocationTests(unittest.TestCase):
    def setUp(self):
        for obj, target in ((radar.tui, "log_and_print"), (radar.tui, "echo"), (radar.logger, "warning")):
            patcher = patch.object(obj, target)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_coordinate_separators_and_invalid_values(self):
        for text in ("24.1234 118.1234", "24.1234,118.1234", " 24.1234 , 118.1234 "):
            self.assertEqual(radar.parse_coordinates(text), (24.1234, 118.1234))
        for text in ("24", "24 118 3", "nan 118", "24 inf", "91 118", "24 181", "24,,118", "24，118"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                radar.parse_coordinates(text)

    def test_jsonl_roundtrip_and_invalid_row_skipping(self):
        rows = [{"latitude": 24.1, "longitude": 118.1, "remark": "教室 A"}, {"latitude": 24.2, "longitude": 118.2, "remark": "教室 B"}]
        with tempfile.TemporaryDirectory() as directory, patch.object(config, "CONFIG_DIR", Path(directory)):
            self.assertEqual(config.load_radar_locations(), [])
            config.save_radar_locations(rows)
            self.assertEqual(config.load_radar_locations(), rows)
            lines = (Path(directory) / "radar_locations.jsonl").read_text(encoding="utf-8").splitlines()
            self.assertEqual([json.loads(line) for line in lines], rows)

            valid = {"latitude": 24, "longitude": 118, "remark": "valid"}
            bad = ["{broken", '{"latitude": 91, "longitude": 118, "remark": ""}', '{"latitude": 24, "longitude": 118}', "[]"]
            (Path(directory) / "radar_locations.jsonl").write_text("\n".join([json.dumps(valid), *bad, "", json.dumps(valid)]), encoding="utf-8")
            with self.assertLogs("xmu_rollcall.config", level="WARNING") as logs:
                self.assertEqual(config.load_radar_locations(), [valid, valid])
            self.assertEqual(len(logs.output), 4)
            self.assertIn("line 2", logs.output[0])

    def test_saved_locations_advance_past_http_rejections_and_stop_at_first_success(self):
        rows = [{"latitude": n, "longitude": 118, "remark": str(n)} for n in (24, 25, 26, 27)]
        session = Mock()
        session.put.side_effect = [make_response(status=s, real=True) for s in (400, 403, 200)]
        with patch.object(config, "load_radar_locations", return_value=rows), patch.object(radar.tui, "prompt") as prompt:
            self.assertTrue(radar.answer_radar(session, 42))
        self.assertEqual([call.kwargs["json"]["latitude"] for call in session.put.call_args_list], [24, 25, 26])
        prompt.assert_not_called()

    def test_all_failed_then_invalid_input_then_manual_submission(self):
        session = Mock()
        session.put.side_effect = [make_response(status=s, real=True) for s in (400, 403, 200)]
        rows = [{"latitude": n, "longitude": 118, "remark": ""} for n in (24, 25)]
        with patch.object(config, "load_radar_locations", return_value=rows), \
             patch.object(radar.tui, "prompt", side_effect=["nan 118", "24.1234,118.1234"]):
            self.assertTrue(radar.answer_radar(session, 42))
        self.assertEqual([call.kwargs["json"]["latitude"] for call in session.put.call_args_list], [24, 25, 24.1234])
        self.assertEqual(session.put.call_args.kwargs["json"]["longitude"], 118.1234)

    def test_empty_list_manual_failure_and_skip(self):
        for text, expected_calls in (("24 118", 1), ("", 0)):
            with self.subTest(text=text):
                session = Mock()
                session.put.return_value = make_response(status=400, real=True)
                with patch.object(config, "load_radar_locations", return_value=[]), patch.object(radar.tui, "prompt", return_value=text):
                    self.assertFalse(radar.answer_radar(session, 42))
                self.assertEqual(session.put.call_count, expected_calls)

    def test_retryable_failures_stop_fallback_and_propagate(self):
        rows = [{"latitude": n, "longitude": 118, "remark": ""} for n in (24, 25)]
        for failure in (requests.Timeout("offline"), requests.ConnectionError("disconnected"), make_response(status=503, real=True)):
            with self.subTest(mode="saved", failure=failure):
                session = Mock()
                session.put.side_effect = [failure]
                expected = type(failure) if isinstance(failure, Exception) else requests.HTTPError
                with patch.object(config, "load_radar_locations", return_value=rows), \
                     patch.object(radar.tui, "prompt") as prompt, self.assertRaises(expected):
                    radar.answer_radar(session, 42)
                session.put.assert_called_once()
                prompt.assert_not_called()

        resp, session = make_response(status=503, real=True), Mock()
        session.put.return_value = resp
        with patch.object(config, "load_radar_locations", return_value=[]), \
             patch.object(radar.tui, "prompt", return_value="24 118") as prompt, self.assertRaises(requests.HTTPError) as raised:
            radar.answer_radar(session, 42)
        self.assertIs(raised.exception.response, resp)
        session.put.assert_called_once()
        prompt.assert_called_once()


if __name__ == "__main__":
    unittest.main()
