import io
import ssl
import unittest
from unittest.mock import Mock, patch

import requests
from urllib3.exceptions import MaxRetryError, SSLError as UrllibSSLError

from xmu_rollcall import config, monitor, network, rollcall_handler, utils, verify
try:
    from tests._helpers import UNSET, make_response, rollcall, run_monitor
except ImportError:
    from _helpers import UNSET, make_response, rollcall, run_monitor


class NetworkTests(unittest.TestCase):
    def test_is_retryable_classification(self):
        eof = ssl.SSLEOFError(8, "[SSL: UNEXPECTED_EOF_WHILE_READING] EOF occurred in violation of protocol")
        wrapped_eof = requests.exceptions.SSLError(MaxRetryError(None, "/api/radar/rollcalls", reason=UrllibSSLError(eof)))
        retryable = [
            requests.Timeout("Read timed out"), requests.ConnectionError("disconnected"),
            requests.exceptions.ChunkedEncodingError("incomplete"),
            wrapped_eof, requests.exceptions.SSLError(str(wrapped_eof)), requests.exceptions.SSLError(ssl.SSLEOFError(8, "EOF")),
            *(requests.HTTPError(response=make_response(status=s, real=True)) for s in (408, 429, 500, 502, 503, 504)),
        ]
        for exc in retryable:
            with self.subTest(retryable=exc):
                self.assertTrue(network.is_retryable(exc))

        non_retryable = [
            ValueError("bad JSON"), requests.exceptions.SSLError(),
            *(requests.exceptions.SSLError(MaxRetryError(None, "/", reason=UrllibSSLError(err)))
              for err in (ssl.SSLCertVerificationError(1, "CERTIFICATE_VERIFY_FAILED"), ssl.SSLError(1, "WRONG_VERSION_NUMBER"))),
            *(requests.HTTPError(response=make_response(status=s, real=True)) for s in (400, 401, 403)),
        ]
        for exc in non_retryable:
            with self.subTest(non_retryable=exc):
                self.assertFalse(network.is_retryable(exc))

    def test_disabled_monitor_retries_exit_on_first_error(self):
        for error in (requests.Timeout("Read timed out"), requests.exceptions.SSLError("UNEXPECTED_EOF_WHILE_READING"), make_response(status=503)):
            with self.subTest(error=error):
                res = run_monitor(self, [error], disable_retry=True)
                self.assertEqual((res.code, res.session.get.call_count), (1, 1))
                self.assertFalse(any(s >= 5 for s in res.sleeps))
                self.assertNotIn("Retry 1/10", res.output)

    def test_retry_and_limit_reports_render_in_red(self):
        error = requests.ConnectionError("Connection reset [details]\nOriginal server error")
        with patch.object(monitor.tui.console, "print") as output, patch.object(monitor.logger, "warning") as log:
            monitor._report_retry(error, 5, 1)
        rendered = output.call_args.args[0]
        self.assertEqual(rendered.style, "red")
        for token in (str(error), "ConnectionError:", "Retry 1/10 in 5s"):
            self.assertIn(token, rendered.plain)
        log.assert_called_once_with(rendered.plain)

        with patch.object(monitor.tui.console, "print") as output, patch.object(monitor.logger, "error") as log:
            monitor._report_retry_limit(requests.Timeout("Read timed out"))
        rendered = output.call_args.args[0]
        self.assertEqual(rendered.style, "red")
        self.assertIn("Timeout: Read timed out", rendered.plain)
        self.assertIn("retry limit reached (10 retries)", rendered.plain)
        log.assert_called_once_with(rendered.plain)

    def test_radar_failure_refreshes_authoritative_state_without_prompting(self):
        pending = rollcall(course_title="Radar", created_by_name="Teacher", department_name="School", is_number=False, is_radar=True)
        signed = {**pending, "status": "on_call_fine", "rollcall_status": "on_call_fine"}
        locs = [{"latitude": 24, "longitude": 118, "remark": "a"}, {"latitude": 25, "longitude": 118, "remark": "b"}]
        for failure in (requests.Timeout("offline"), make_response(status=429), make_response(status=503)):
            for disabled in (False, True):
                with self.subTest(failure=failure, disabled=disabled):
                    def process(data, session, account):
                        session.put.side_effect = [failure]
                        return rollcall_handler.process_rollcalls(data, session, {**account, "rollcall_settings": {"wait_before_answer": False}})

                    with patch.object(config, "load_radar_locations", return_value=locs), patch.object(monitor.tui, "prompt") as prompt:
                        res = run_monitor(
                            self,
                            [make_response({"rollcalls": [pending]}), make_response({"rollcalls": [signed]}), KeyboardInterrupt()],
                            process=process, disable_retry=disabled,
                        )
                    self.assertEqual(res.code, 1 if disabled else 0)
                    self.assertEqual(res.session.get.call_count, 1 if disabled else 3)
                    self.assertEqual([s for s in res.sleeps if s >= 5], [] if disabled else [5])
                    res.session.put.assert_called_once()
                    prompt.assert_not_called()

    def test_each_recovery_clears_retry_output_before_redrawing(self):
        output, checkpoints = io.StringIO(), []
        outcomes = iter([requests.ConnectionError(), requests.Timeout(), make_response(), requests.Timeout(), make_response(), KeyboardInterrupt()])

        def fetch(*args, **kwargs):
            checkpoints.append(output.getvalue())
            outcome = next(outcomes)
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome

        res = run_monitor(self, fetch, terminal_output=output)
        self.assertEqual(res.code, 0)
        for before, after in ((2, 3), (4, 5)):
            with self.subTest(recovery=before):
                self.assertTrue(checkpoints[after][len(checkpoints[before]):].startswith("\x1b[2J\x1b[H"))

    def test_monitor_stops_after_ten_retries(self):
        res = run_monitor(self, [requests.ConnectionError() for _ in range(11)])
        self.assertEqual((res.code, res.session.get.call_count), (1, 11))
        self.assertEqual([s for s in res.sleeps if s >= 5], [5, 10, 20, 40] + [60] * 6)
        self.assertIn("retry limit reached (10 retries)", res.output)

    def test_last_retry_recovers_resets_backoff_and_uses_request_timeout(self):
        res = run_monitor(
            self,
            [requests.Timeout() for _ in range(10)] + [make_response()]
            + [requests.Timeout() for _ in range(10)] + [make_response(), KeyboardInterrupt()],
        )
        self.assertEqual((res.code, res.session.get.call_count), (0, 23))
        self.assertEqual([s for s in res.sleeps if s >= 5], ([5, 10, 20, 40] + [60] * 6) * 2)
        for call in res.session.get.call_args_list:
            self.assertEqual(call.kwargs["timeout"], network.REQUEST_TIMEOUT)

    def test_monitor_retries_transient_errors_and_stops_on_permanent_errors(self):
        res = run_monitor(self, [
            make_response(status=503), requests.exceptions.ChunkedEncodingError(),
            requests.exceptions.SSLError(ssl.SSLEOFError(8, "EOF")), make_response(), KeyboardInterrupt(),
        ])
        self.assertEqual(res.code, 0)
        self.assertEqual([s for s in res.sleeps if s >= 5], [5, 10, 20])

        for error in (ValueError("bad JSON"), requests.exceptions.SSLError(), make_response(status=401)):
            with self.subTest(error=error):
                res = run_monitor(self, [error])
                self.assertEqual((res.code, res.session.get.call_count), (1, 1))
                self.assertNotIn(5, res.sleeps)

    def test_startup_network_errors_fail_without_retry(self):
        for cached in (True, False):
            with self.subTest(cached=cached), patch.object(monitor, "_report_retry") as retry:
                error = requests.Timeout("startup failure")
                kwargs = {"verify_session": error} if cached else {"verify_session": UNSET, "xmulogin": error}
                with self.assertRaises(requests.Timeout) as raised:
                    run_monitor(self, has_saved_session=cached, expect_exit=False, **kwargs)
                self.assertIs(raised.exception, error)
                retry.assert_not_called()

    def test_interrupted_processing_is_not_cached_as_handled(self):
        data = {"rollcalls": [{"id": 123}]}
        res = run_monitor(self, [make_response(data), make_response(data), KeyboardInterrupt()],
                          process=[requests.Timeout(), {"rollcalls": []}])
        self.assertEqual((res.code, res.handler.call_count), (0, 2))

    def test_interrupt_during_backoff_exits_cleanly(self):
        res = run_monitor(self, [requests.ConnectionError()], interrupt_delay=5)
        self.assertEqual((res.code, res.session.get.call_count), (0, 1))

    def test_monitor_preserves_polling_and_restores_terminal(self):
        res = run_monitor(
            self, [make_response({"rollcalls": [{"id": 123}]})],
            process=lambda *args, **kwargs: {"rollcalls": []},
            sleep_side_effect=[None, None, None, KeyboardInterrupt()],
        )
        self.assertEqual((res.code, res.live.start.call_count), (0, 2))

    def test_wait_timeout_requeries_same_rollcall_and_fetches_a_fresh_code(self):
        data = {"rollcalls": [rollcall()]}
        fake_push = Mock()
        fake_push.status.return_value = {"namespace_connected": True, "stage": "observing", "retry_seconds": 0}
        fake_push.is_discarded.return_value = False
        # Round 1 reads "1234" then times out before submit; Round 2 reads "5678" before and after wait.
        fake_push.get_code.side_effect = ["1234", "5678", "5678"]
        with patch.object(rollcall_handler.time, "monotonic", side_effect=lambda: monitor.time.time()), patch.object(
            rollcall_handler, "_fetch_attendance", side_effect=[(0, 20)] * 60 + [(20, 20)]
        ), patch.object(verify, "submit_number_code", return_value=True) as submit:
            res = run_monitor(
                self, [make_response(data), make_response(data), KeyboardInterrupt()],
                process=rollcall_handler.process_rollcalls, number_push=fake_push,
            )
        self.assertEqual((res.code, res.session.get.call_count, res.handler.call_count, fake_push.get_code.call_count), (0, 3, 2, 3))
        submit.assert_called_once()
        self.assertEqual(submit.call_args.args[2], "5678")

    def test_verify_session_expiration_and_error_handling(self):
        session = Mock()
        session.get.side_effect = requests.Timeout()
        with self.assertRaises(requests.Timeout):
            utils.verify_session(session)

        for outcome in (
            make_response(status=401), make_response(status=302), requests.TooManyRedirects("Exceeded 30 redirects."),
            make_response(content='\ufeff{"name": "Test"}'), make_response(content="<html>Login required</html>"), make_response(content=""),
        ):
            with self.subTest(outcome=outcome):
                session = Mock()
                if isinstance(outcome, BaseException):
                    session.get.side_effect = outcome
                else:
                    session.get.return_value = outcome
                self.assertEqual(utils.verify_session(session), {})
                self.assertFalse(session.get.call_args.kwargs["allow_redirects"])

    def test_invalid_cached_session_falls_back_to_credentials(self):
        for outcome in (make_response(status=302), requests.TooManyRedirects("Exceeded 30 redirects."), make_response(content='\ufeff{"name": "Test"}')):
            with self.subTest(outcome=outcome):
                cached_session, fresh_session = Mock(), Mock()
                if isinstance(outcome, BaseException):
                    cached_session.get.side_effect = outcome
                else:
                    cached_session.get.return_value = outcome
                fresh_session.get.side_effect = KeyboardInterrupt()
                res = run_monitor(self, session=cached_session, verify_session=UNSET, xmulogin=fresh_session)
                self.assertEqual(res.code, 0)
                res.login.assert_called_once_with(type=3, username="test", password="unused")
                res.save.assert_called_once_with(fresh_session, 1)
                fresh_session.get.assert_called_once()

    def test_api_failures_reach_monitor_without_replaying_submission(self):
        for op in (lambda s: verify.submit_number_code(s, 42, "1234"), lambda s: rollcall_handler._fetch_attendance(s, 42)):
            with self.subTest(op=op):
                session = Mock(headers={})
                session.get.side_effect = session.put.side_effect = requests.Timeout()
                with self.assertRaises(requests.Timeout):
                    op(session)
                self.assertEqual(session.get.call_count + session.put.call_count, 1)

        for status in (429, 503):
            with self.subTest(status=status):
                session = Mock(headers={})
                session.put.return_value = make_response(status=status, url="https://lnt.xmu.edu.cn/api/rollcall/42/answer_number_rollcall")
                with self.assertRaises(requests.HTTPError):
                    verify.submit_number_code(session, 42, "0026")
                session.put.assert_called_once()


if __name__ == "__main__":
    unittest.main()
