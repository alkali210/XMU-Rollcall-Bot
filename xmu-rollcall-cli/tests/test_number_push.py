"""Offline tests for Socket.IO number-rollcall push listener and monitor integration."""
from contextlib import ExitStack
from email.utils import formatdate
import io
import json
import os
import socket
import ssl
import threading
import unittest
from unittest.mock import MagicMock, Mock, patch

import requests
from rich.cells import cell_len
from rich.console import Console

from xmu_rollcall import monitor, number_push as np, rollcall_handler as handler, tui, verify


class NumberPushUnitTests(unittest.TestCase):
    def setUp(self):
        self.now = 1800000000.0
        self.mono = 100.0
        self.wake = threading.Event()
        self.push = self.make_push()

    def tearDown(self):
        self.push.close()

    def provider(self):
        session = requests.Session()
        session.cookies.set("synthetic_session", "COOKIE_TEST_ONLY", domain=np.HOST)
        return session

    def make_push(self, expected_student_id=81, courses=None):
        push = np.NumberPush(
            self.provider,
            wake_event=self.wake,
            expected_student_id=expected_student_id,
            courses=courses,
        )
        push._clock = lambda: self.now
        push._monotonic = lambda: self.mono
        return push

    def authenticate(self, push=None, sid="81"):
        push = push or self.push
        with push._lock:
            push._adopt_student_locked(sid)
            push._authenticated = True

    def packet(self, name="number_rollcall_start", body=None):
        body = (
            {"course_id": 7, "rollcall_id": 42, "number_code": "0123"}
            if body is None
            else body
        )
        return f"42{np.NAMESPACE}," + json.dumps([name, body])

    def advance(self, seconds):
        self.now += seconds
        self.mono += seconds

    def test_candidate_exact_and_unique_rollcall_lookup_and_wake(self):
        self.authenticate()
        self.push.handle_packet(self.packet())
        self.assertEqual(self.push.get_code(42, 7), "0123")
        self.assertEqual(self.push.get_code("42", "7"), "0123")
        self.assertEqual(self.push.get_code(42), "0123")
        self.assertIsNone(self.push.get_code(42, 8))
        self.assertIsNone(self.push.get_code(43, 7))
        self.assertTrue(self.wake.is_set())

    def test_ambiguous_rollcall_without_course_id_fails_closed(self):
        self.authenticate()
        self.push.handle_packet(self.packet(body={"course_id": 7, "rollcall_id": 42, "number_code": "0123"}))
        self.push.handle_packet(self.packet(body={"course_id": 8, "rollcall_id": 42, "number_code": "4567"}))
        self.assertIsNone(self.push.get_code(42))
        self.assertEqual(self.push.get_code(42, 7), "0123")
        self.assertEqual(self.push.get_code(42, 8), "4567")

    def test_unverified_session_never_exposes_code(self):
        self.push.handle_packet(self.packet())
        self.assertIsNone(self.push.get_code(42, 7))
        self.assertFalse(self.wake.is_set())

    def test_schema_rejects_bad_codes_ids_and_non_start_events(self):
        self.authenticate()
        bad_codes = [1234, None, True, "123", "12345", " 1234", "１２３４", "١٢٣٤", "1234\n", {"code": "0123"}]
        for value in bad_codes:
            self.push.handle_packet(self.packet(body={"course_id": 7, "rollcall_id": 42, "number_code": value}))
            self.assertIsNone(self.push.get_code(42, 7))
        for field in ("course_id", "rollcall_id"):
            for value in (True, 7.0, "-7", "07", None, [], {}, "x"):
                body = {"course_id": 7, "rollcall_id": 42, "number_code": "0123", field: value}
                self.push.handle_packet(self.packet(body=body))
                self.assertIsNone(self.push.get_code(42, 7))
        self.push.handle_packet(self.packet("student_answer_rollcall"))
        self.push.handle_packet(self.packet("entered_time_table"))
        self.push.handle_packet(f'42{np.NAMESPACE},["entered_time_table"]')
        self.assertEqual(self.push.status()["candidate_count"], 0)

    def test_duplicate_json_keys_and_invalid_constants_rejected(self):
        self.authenticate()
        for body in (
            '{"course_id":7,"course_id":8,"rollcall_id":42,"number_code":"0123"}',
            '{"course_id":7,"rollcall_id":42,"number_code":"0123","number_code":"4567"}',
            '{"course_id":7,"rollcall_id":42,"number_code":"0123","extra":NaN}',
        ):
            with self.assertRaises(ValueError):
                self.push.handle_packet(f'42{np.NAMESPACE},["number_rollcall_start",{body}]')
        self.assertIsNone(self.push.get_code(42, 7))

    def test_optional_course_scope_filters_events_and_prunes(self):
        self.authenticate()
        self.push.set_courses([7])
        self.push.handle_packet(self.packet(body={"course_id": 9, "rollcall_id": 42, "number_code": "0123"}))
        self.assertIsNone(self.push.get_code(42, 9))
        self.push.handle_packet(self.packet(body={"course_id": 7, "rollcall_id": 42, "number_code": "0123"}))
        self.assertEqual(self.push.get_code(42, 7), "0123")
        self.push.set_courses([8])
        self.assertEqual(self.push.status()["candidate_count"], 0)

    def test_duplicate_start_updates_code_without_extending_ttl(self):
        self.authenticate()
        self.push.handle_packet(self.packet())
        original_expiry = self.push._candidates[("7", "42")]["expires"]
        self.advance(1200)
        self.push.handle_packet(self.packet(body={"course_id": 7, "rollcall_id": 42, "number_code": "4567"}))
        self.assertEqual(self.push.get_code(42, 7), "4567")
        self.assertEqual(self.push._candidates[("7", "42")]["expires"], original_expiry)
        self.advance(600)
        self.assertIsNone(self.push.get_code(42, 7))

    def test_clock_rollback_cannot_extend_candidate_or_tombstone_ttl(self):
        self.authenticate()
        self.push.handle_packet(self.packet())
        self.mono += np.TTL
        self.now += 1
        self.assertIsNone(self.push.get_code(42, 7))

        self.push.discard(43, 7)
        self.now -= 600
        self.mono += 10
        self.push.handle_packet(self.packet(body={"course_id": 7, "rollcall_id": 43, "number_code": "0123"}))
        self.assertIsNone(self.push.get_code(43, 7))
        self.assertTrue(self.push.is_discarded(43, 7))
        self.mono += np.TTL
        self.assertFalse(self.push.is_discarded(43, 7))

    def test_stop_and_discard_block_replayed_start(self):
        self.authenticate()
        self.push.handle_packet(self.packet())
        self.push.handle_packet(self.packet("instructor_stop_rollcall", {"course_id": 7, "rollcall_id": 42}))
        self.push.handle_packet(self.packet())
        self.assertIsNone(self.push.get_code(42, 7))
        self.assertTrue(self.push.is_discarded(42, 7))

        self.push.handle_packet(self.packet(body={"course_id": 8, "rollcall_id": 43, "number_code": "4567"}))
        self.push.discard(43)
        self.push.handle_packet(self.packet(body={"course_id": 8, "rollcall_id": 43, "number_code": "4567"}))
        self.assertIsNone(self.push.get_code(43, 8))
        self.assertTrue(self.push.is_discarded(43))

    def test_max_candidates_cap(self):
        self.authenticate()
        for rid in range(1, 21):
            self.advance(1)
            self.push.handle_packet(self.packet(body={"course_id": 7, "rollcall_id": rid, "number_code": "0123"}))
        self.assertEqual(self.push.status()["candidate_count"], np.MAX_CANDIDATES)

    def test_protocol_send_allowlist_and_packet_errors(self):
        connection = MagicMock()
        self.push._connection = connection
        self.push.handle_packet('0{"sid":"SYNTHETIC_SID","pingInterval":25000,"pingTimeout":20000}')
        self.push.handle_packet("2")
        for ack in (f"40{np.NAMESPACE}", f'40{np.NAMESPACE},{{"sid":"SYNTHETIC_SID"}}'):
            self.push.handle_packet(ack)
        self.assertEqual(self.push.status()["namespace_connections"], 1)
        self.assertEqual([call.args[0] for call in connection.send.call_args_list], [f"40{np.NAMESPACE},", "3"])
        with self.assertRaises(ValueError):
            np.send_protocol(connection, f'42{np.NAMESPACE},["write"]')
        self.assertNotIn("SYNTHETIC_SID", json.dumps(self.push.status()))

        for bad_packet in (
            b"binary",
            "x" * (np.MAX_PACKET + 1),
            "0[]",
            '0{"pingInterval":true}',
            '0{"pingTimeout":-1}',
            '0{"pingInterval":NaN}',
            f"42{np.NAMESPACE},{{}}",
            f'42{np.NAMESPACE},["number_rollcall_start",{{}},{{}}]',
        ):
            with self.assertRaises(ValueError):
                self.push.handle_packet(bad_packet)
        for close_packet in ("1", f"41{np.NAMESPACE}", f"41{np.NAMESPACE},"):
            with self.assertRaises(np.ClosedConnection):
                self.push.handle_packet(close_packet)
        for auth_packet in (f"44{np.NAMESPACE}", f"44{np.NAMESPACE},"):
            with self.assertRaises(np.AuthRequired):
                self.push.handle_packet(auth_packet)

    def test_status_contains_no_sensitive_values(self):
        self.authenticate()
        self.push.handle_packet(self.packet())
        self.push._failure(ConnectionError("MUST_NOT_LEAK_SECRET"))
        text = json.dumps(self.push.status())
        for forbidden in ("0123", "COOKIE_TEST_ONLY", "MUST_NOT_LEAK_SECRET", "course_id", "rollcall_id", "student_id", "number_code"):
            self.assertNotIn(forbidden, text)

    def test_backoff_retry_after_and_transient_vs_auth_failures(self):
        self.authenticate()
        self.push.handle_packet(self.packet())
        # Transient disconnect retains recently authenticated in-memory candidate.
        delays = []
        for _ in range(6):
            self.push._failure(ConnectionError("network blip"))
            delays.append(self.push._retry_until - self.now)
            self.advance(delays[-1])
        self.assertEqual(delays, [30, 60, 120, 240, 300, 300])
        self.assertEqual(self.push.get_code(42, 7), "0123")

        # Auth failure immediately invalidates access and stops retrying until refresh.
        self.push._failure(np.AuthRequired())
        self.assertTrue(self.push.status()["auth_refresh_required"])
        self.assertIsNone(self.push.get_code(42, 7))
        self.push.refresh_session()
        self.assertFalse(self.push.status()["auth_refresh_required"])

        self.push._failure(np.ResponseDenied(403))
        self.assertEqual(self.push.status()["retry_seconds"], 300)
        self.push._failure(np.ResponseDenied(429, {"Retry-After": "900"}))
        self.assertEqual(self.push.status()["retry_seconds"], 900)
        self.assertEqual(np.retry_after(formatdate(self.now + 900, usegmt=True), self.now), self.now + 900)

    def test_ipv4_verified_tls_connect(self):
        raw, context = MagicMock(), MagicMock()
        with patch.object(
            np.socket,
            "getaddrinfo",
            return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.1", 443))],
        ) as dns, patch.object(np.socket, "socket", return_value=raw), patch.object(
            np.ssl, "create_default_context", return_value=context
        ):
            self.assertIs(np.ipv4_tls_connect(lambda: False), context.wrap_socket.return_value)
            dns.assert_called_once_with(np.HOST, 443, socket.AF_INET, socket.SOCK_STREAM)
            context.wrap_socket.assert_called_once_with(raw, server_hostname=np.HOST)
        real_ctx = np._tls_context()
        self.assertTrue(real_ctx.check_hostname)
        self.assertEqual(real_ctx.verify_mode, ssl.CERT_REQUIRED)

    def test_tls_context_falls_back_to_certifi_when_default_store_empty(self):
        if np.certifi is None:
            self.skipTest("certifi unavailable")
        empty_ctx = MagicMock()
        empty_ctx.cert_store_stats.return_value = {"x509_ca": 0}
        with patch.object(np.ssl, "create_default_context", return_value=empty_ctx):
            self.assertIs(np._tls_context(), empty_ctx)
        empty_ctx.load_verify_locations.assert_called_once_with(cafile=np.certifi.where())

        fallback_ctx = MagicMock()
        with patch.object(
            np.ssl,
            "create_default_context",
            side_effect=[FileNotFoundError("missing cert.pem"), fallback_ctx],
        ) as create_ctx:
            self.assertIs(np._tls_context(), fallback_ctx)
        self.assertEqual(create_ctx.call_args_list[1].kwargs, {"cafile": np.certifi.where()})

    def test_attempt_uses_session_proxy_without_raw_ipv4_bypass(self):
        session = self.provider()
        profile_resp = MagicMock()
        profile_resp.status_code = 200
        profile_resp.headers = {"Content-Type": "application/json"}
        profile_resp.content = json.dumps({"id": 81, "name": "Test"}).encode("utf-8")
        ws = MagicMock()
        ws.getstatus.return_value = 101
        ws.handshake_response = None
        packets = iter([
            '0{"sid":"PRIVATE_SID_TEST"}',
            f"40{np.NAMESPACE},",
            self.packet(),
            "",
        ])
        ws.recv.side_effect = lambda: next(packets)
        self.push._provider = lambda: session
        clean_keys = [
            key
            for name in ("http_proxy", "https_proxy", "all_proxy", "no_proxy")
            for key in (name, name.upper())
        ]
        with patch.dict(os.environ, {}, clear=False), patch.object(
            session, "get"
        ) as get_mock, patch.object(
            np.websocket, "WebSocket", return_value=ws
        ) as ws_cls, patch.object(np, "ipv4_tls_connect") as tls:
            for key in clean_keys:
                os.environ.pop(key, None)
            os.environ["HTTPS_PROXY"] = "http://proxyuser:PROXY_SECRET_TEST@127.0.0.1:7890"
            os.environ["NO_PROXY"] = "localhost,127.0.0.1"
            get_mock.return_value.__enter__.return_value = profile_resp
            self.push._attempt(self.push._epoch)

        tls.assert_not_called()
        ssl_ctx = ws_cls.call_args.kwargs["sslopt"]["context"]
        self.assertTrue(ssl_ctx.check_hostname)
        self.assertEqual(ssl_ctx.verify_mode, ssl.CERT_REQUIRED)
        kwargs = ws.connect.call_args.kwargs
        self.assertNotIn("socket", kwargs)
        self.assertEqual(kwargs["http_proxy_host"], "127.0.0.1")
        self.assertEqual(kwargs["http_proxy_port"], 7890)
        self.assertEqual(kwargs["proxy_type"], "http")
        self.assertEqual(kwargs["http_proxy_auth"], ("proxyuser", "PROXY_SECRET_TEST"))
        self.assertEqual(self.push.get_code(42, 7), "0123")
        self.assertNotIn("PROXY_SECRET_TEST", json.dumps(self.push.status()))

    def test_no_proxy_or_disabled_trust_env_keeps_direct_path(self):
        session = self.provider()
        clean_keys = [
            key
            for name in ("http_proxy", "https_proxy", "all_proxy", "no_proxy")
            for key in (name, name.upper())
        ]
        with patch.dict(os.environ, {}, clear=False):
            for key in clean_keys:
                os.environ.pop(key, None)
            os.environ["HTTPS_PROXY"] = "http://127.0.0.1:7890"
            os.environ["NO_PROXY"] = np.HOST
            self.assertEqual(np._resolve_websocket_proxy(session), {})

            os.environ["NO_PROXY"] = ""
            session.trust_env = False
            self.assertEqual(np._resolve_websocket_proxy(session), {})

    def fake_transport(self, profile_id=81, status=200):
        session, response, ws = MagicMock(), MagicMock(), MagicMock()
        response.status_code = status
        response.headers = {"Content-Type": "application/json"}
        response.content = json.dumps({"id": profile_id, "name": "PRIVATE_PROFILE_TEST"}).encode()
        session.get.return_value.__enter__.return_value = response
        session.prepare_request.return_value.headers = {"Cookie": "synthetic=COOKIE_TEST_ONLY"}
        ws.getstatus.return_value = 101
        ws.handshake_response = None
        return session, response, ws

    def test_attempt_lifecycle_and_profile_identity_check(self):
        session, _, ws = self.fake_transport(profile_id=81)
        packets = iter([
            '0{"sid":"PRIVATE_SID_TEST"}',
            f'42{np.NAMESPACE},["entered_time_table"]',
            f"40{np.NAMESPACE},",
            self.packet(),
            "",
        ])
        ws.recv.side_effect = lambda: next(packets)
        self.push._provider = lambda: session
        with patch.object(np.websocket, "WebSocket", return_value=ws), patch.object(
            np, "ipv4_tls_connect", return_value=MagicMock()
        ):
            self.push._attempt(self.push._epoch)
        session.get.assert_called_once_with(
            f"{np.network.BASE_URL}/api/profile",
            allow_redirects=False,
            timeout=(5, 10),
        )
        self.assertEqual(ws.connect.call_args.args, (np.SOCKET_URL,))
        self.assertEqual(ws.connect.call_args.kwargs["redirect_limit"], 0)
        self.assertEqual(self.push.status()["namespace_connections"], 1)
        self.assertEqual(self.push.get_code(42, 7), "0123")
        ws.close.assert_called_once_with(timeout=1)
        session.close.assert_called_once()

        # Mismatched profile identity must not connect websocket.
        bad_push = self.make_push(expected_student_id=81)
        bad_session, _, _ = self.fake_transport(profile_id=82)
        bad_push._provider = lambda: bad_session
        with patch.object(np, "ipv4_tls_connect") as tls:
            bad_push._attempt(bad_push._epoch)
        tls.assert_not_called()
        self.assertTrue(bad_push.status()["auth_refresh_required"])
        bad_push.close()


class NumberPushIntegrationTests(unittest.TestCase):
    def make_push(self):
        push = np.NumberPush(lambda: None)
        with push._lock:
            push._adopt_student_locked("81")
            push._authenticated = True
        return push

    def rollcall(self, **changes):
        value = dict(
            course_id=7,
            course_title="高等数学",
            created_by_name="陈老师",
            department_name="数学学院",
            is_expired=False,
            is_number=True,
            is_radar=False,
            rollcall_id=42,
            rollcall_status="absent",
            scored=False,
            status="absent",
        )
        value.update(changes)
        return value

    def test_send_code_prefers_push_and_discards_after_submit(self):
        push = self.make_push()
        push.handle_packet(f'42{np.NAMESPACE},["number_rollcall_start",{{"course_id":7,"rollcall_id":42,"number_code":"0026"}}]')
        session = Mock()
        session.headers = {}
        session.put.return_value.status_code = 200
        with patch.object(verify.tui, "log_and_print"), patch.object(verify.time, "sleep"):
            ok = verify.send_code(session, 42, number_push=push, course_id=7)
        self.assertTrue(ok)
        session.get.assert_not_called()
        self.assertEqual(session.put.call_args.kwargs["json"]["numberCode"], "0026")
        self.assertIsNone(push.get_code(42, 7))
        self.assertTrue(push.is_discarded(42, 7))

    def test_send_code_returns_false_without_http_fallback_when_push_has_no_code(self):
        push = self.make_push()
        session = Mock()
        session.headers = {}
        with patch.object(verify.tui, "log_and_print"):
            ok = verify.send_code(session, 42, number_push=push, course_id=7)
        self.assertFalse(ok)
        session.get.assert_not_called()
        session.put.assert_not_called()

    def test_stop_event_during_wait_cancels_submission(self):
        push = self.make_push()
        push.handle_packet(f'42{np.NAMESPACE},["number_rollcall_start",{{"course_id":7,"rollcall_id":42,"number_code":"0026"}}]')
        session = Mock()
        session.headers = {}

        def before_submit(code):
            self.assertEqual(code, "0026")
            push.handle_packet(f'42{np.NAMESPACE},["instructor_stop_rollcall",{{"course_id":7,"rollcall_id":42}}]')
            return True

        with patch.object(verify.tui, "log_and_print"):
            ok = verify.send_code(session, 42, before_submit=before_submit, number_push=push, course_id=7)
        self.assertFalse(ok)
        session.put.assert_not_called()

    def test_wait_timeout_keeps_push_code_for_next_round(self):
        push = self.make_push()
        push.handle_packet(f'42{np.NAMESPACE},["number_rollcall_start",{{"course_id":7,"rollcall_id":42,"number_code":"0026"}}]')
        session = Mock()
        session.headers = {}
        with patch.object(verify.tui, "log_and_print"):
            ok = verify.send_code(session, 42, before_submit=lambda _: False, number_push=push, course_id=7)
        self.assertFalse(ok)
        session.put.assert_not_called()
        self.assertEqual(push.get_code(42, 7), "0026")

    def test_handler_discards_push_code_when_already_answered(self):
        push = self.make_push()
        push.handle_packet(f'42{np.NAMESPACE},["number_rollcall_start",{{"course_id":7,"rollcall_id":42,"number_code":"0026"}}]')
        session = Mock()
        with patch.object(handler.tui, "log_and_print"):
            result = handler.process_rollcalls(
                {"rollcalls": [self.rollcall(status="on_call_fine")]},
                session,
                number_push=push,
            )
        self.assertEqual(len(result["rollcalls"]), 1)
        self.assertIsNone(push.get_code(42, 7))
        self.assertTrue(push.is_discarded(42, 7))

    def test_monitor_starts_wakes_and_closes_number_push(self):
        session = Mock()
        session.get.side_effect = [
            Mock(status_code=200, json=lambda: {"rollcalls": []}),
            Mock(status_code=200, json=lambda: {"rollcalls": [self.rollcall()]}),
            KeyboardInterrupt(),
        ]
        clock = [1000.0]
        fake_push = Mock()
        fake_push.status.return_value = {"namespace_connected": True, "stage": "observing", "retry_seconds": 0}
        captured_wake = {}

        def make_fake_push(sess, profile=None, wake_event=None):
            captured_wake["event"] = wake_event
            return fake_push

        sleep_calls = 0

        def fake_sleep(seconds):
            nonlocal sleep_calls
            sleep_calls += 1
            clock[0] += seconds
            if sleep_calls == 2:
                # Wake well before the 60s polling interval elapses.
                captured_wake["event"].set()

        with ExitStack() as stack:
            for name, value in {
                "setup_logging": None,
                "_load_monitor_settings": (60, False),
                "has_saved_session": True,
                "load_session": True,
                "verify_session": {"id": 81, "name": "Test"},
                "clear_screen": None,
            }.items():
                stack.enter_context(patch.object(monitor, name, return_value=value))
            stack.enter_context(patch.object(monitor.requests, "Session", return_value=session))
            stack.enter_context(patch.object(monitor, "_create_number_push", side_effect=make_fake_push))
            stack.enter_context(patch.object(monitor.time, "time", side_effect=lambda: clock[0]))
            stack.enter_context(patch.object(monitor.time, "sleep", side_effect=fake_sleep))
            stack.enter_context(patch.object(monitor, "Live"))
            stack.enter_context(patch.object(monitor.tui, "console", Console(file=io.StringIO())))
            proc = stack.enter_context(patch.object(monitor, "process_rollcalls", return_value={"rollcalls": []}))
            with self.assertRaises(SystemExit) as stopped:
                monitor.start_monitor({"id": 1, "username": "test", "password": "unused", "name": "Test"})

        self.assertEqual(stopped.exception.code, 0)
        fake_push.start.assert_called_once()
        fake_push.close.assert_called_once()
        self.assertEqual(session.get.call_count, 3)
        proc.assert_called_once()
        self.assertIs(proc.call_args.kwargs["number_push"], fake_push)

    def test_tui_dashboard_renders_push_status_at_multiple_widths(self):
        statuses = [
            ({"namespace_connected": True, "stage": "observing"}, "Number push: Observing"),
            ({"namespace_connected": False, "auth_refresh_required": True}, "Number push: Auth required"),
            ({"namespace_connected": False, "stage": "network_backoff", "retry_seconds": 30}, "Number push: Retry in 30s"),
            ({"namespace_connected": False, "stage": "connecting_socket"}, "Number push: Connecting"),
        ]
        for width in (40, 80, 120):
            for push_status, expected in statuses:
                with self.subTest(width=width, expected=expected):
                    output = io.StringIO()
                    console = Console(file=output, width=width, color_system=None)
                    with patch.object(tui, "console", console):
                        console.print(tui.dashboard("同学", "2026-12-23 12:00:00", "1m", 1, 60, push_status=push_status))
                    text = output.getvalue()
                    self.assertIn(expected, text)
                    self.assertTrue(all(cell_len(line) <= width for line in text.splitlines()))


if __name__ == "__main__":
    unittest.main()
