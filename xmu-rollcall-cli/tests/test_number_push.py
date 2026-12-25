"""Offline tests for Socket.IO number-rollcall push listener and monitor integration."""

import contextlib
from email.utils import formatdate
import io
import json
import socket
import ssl
import sys
import threading
import unittest
from unittest.mock import MagicMock, Mock, patch

import requests

from xmu_rollcall import monitor, number_push as np, rollcall_handler as handler, verify
try:
    from tests._helpers import clean_proxy_env, make_authenticated_push, make_fake_push, make_response, rollcall, run_monitor
except ImportError:
    from _helpers import clean_proxy_env, make_authenticated_push, make_fake_push, make_response, rollcall, run_monitor


class NumberPushUnitTests(unittest.TestCase):
    def setUp(self):
        self.now, self.mono, self.wake = 1800000000.0, 100.0, threading.Event()
        self.push = self.make_push()
        logger_patch = patch.object(np.logger, "warning")
        logger_patch.start()
        self.addCleanup(logger_patch.stop)

    def tearDown(self):
        self.push.close()

    def provider(self):
        session = requests.Session()
        session.cookies.set("synthetic_session", "COOKIE_TEST_ONLY", domain=np.HOST)
        return session

    def make_push(self, expected_student_id=81, courses=None):
        push = np.NumberPush(self.provider, wake_event=self.wake, expected_student_id=expected_student_id, courses=courses)
        push._clock, push._monotonic = lambda: self.now, lambda: self.mono
        return push

    def authenticate(self, push=None, sid="81"):
        push = push or self.push
        with push._lock:
            push._adopt_student_locked(sid)
            push._authenticated = True

    def packet(self, name="number_rollcall_start", body=None):
        body = {"course_id": 7, "rollcall_id": 42, "number_code": "0123"} if body is None else body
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
        self.assertIsNone(self.push.get_code(42, 0))
        self.assertIsNone(self.push.get_code(42, ""))
        self.assertIsNone(self.push.get_code(43, 7))
        self.assertTrue(self.wake.is_set())

    def test_ambiguous_rollcall_without_course_id_fails_closed(self):
        self.authenticate()
        self.push.handle_packet(self.packet(body={"course_id": 7, "rollcall_id": 42, "number_code": "0123"}))
        self.push.handle_packet(self.packet(body={"course_id": 8, "rollcall_id": 42, "number_code": "4567"}))
        self.assertIsNone(self.push.get_code(42))
        self.assertEqual((self.push.get_code(42, 7), self.push.get_code(42, 8)), ("0123", "4567"))

    def test_unverified_session_never_exposes_code(self):
        self.push.handle_packet(self.packet())
        self.assertIsNone(self.push.get_code(42, 7))
        self.assertFalse(self.wake.is_set())

    def test_schema_rejects_bad_codes_ids_and_non_start_events(self):
        self.authenticate()
        for value in (1234, None, True, "123", "12345", " 1234", "１２３４", "١٢٣٤", "1234\n", {"code": "0123"}):
            self.push.handle_packet(self.packet(body={"course_id": 7, "rollcall_id": 42, "number_code": value}))
            self.assertIsNone(self.push.get_code(42, 7))
        for field in ("course_id", "rollcall_id"):
            for value in (True, 7.0, "-7", "07", None, [], {}, "x"):
                self.push.handle_packet(self.packet(body={"course_id": 7, "rollcall_id": 42, "number_code": "0123", field: value}))
                self.assertIsNone(self.push.get_code(42, 7))
        for pkt in (self.packet("student_answer_rollcall"), self.packet("entered_time_table"), f'42{np.NAMESPACE},["entered_time_table"]'):
            self.push.handle_packet(pkt)
        self.assertEqual(self.push.status()["candidate_count"], 0)

    def test_diagnostic_logs_for_invalid_code_disconnect_and_unmatched_lookup(self):
        self.authenticate()
        with self.assertLogs("xmu_rollcall.number_push", level="DEBUG") as push_logs:
            self.push.handle_packet(self.packet(body={"course_id": 7, "rollcall_id": 42, "number_code": None}))
            self.push.handle_packet(self.packet(body={"course_id": 7, "rollcall_id": 42, "number_code": 1234}))
            self.push.handle_packet(self.packet("entered_time_table"))
            self.push._failure(ConnectionError("SECRET_SOCKET_ERR"))
        joined = "\n".join(push_logs.output)
        self.assertIn("invalid number_code (null)", joined)
        self.assertIn("invalid number_code (int)", joined)
        self.assertIn("entered_time_table", joined)
        self.assertIn("retrying in 30s", joined)
        self.assertNotIn("1234", joined)
        self.assertNotIn("SECRET_SOCKET_ERR", joined)

        with patch.object(verify.tui, "log_and_print"), \
             self.assertLogs("xmu_rollcall.verify", level="INFO") as verify_logs:
            self.assertFalse(verify.send_code(Mock(headers={}), 42, number_push=self.push, course_id=7))
        self.assertIn("rollcall_id=42", verify_logs.output[0])
        self.assertIn("has_course_id=True", verify_logs.output[0])
        self.assertIn("push_status=", verify_logs.output[0])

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

        for bad in (b"binary", "x" * (np.MAX_PACKET + 1), "0[]", '0{"pingInterval":true}',
                    '0{"pingTimeout":-1}', '0{"pingInterval":NaN}', f"42{np.NAMESPACE},{{}}",
                    f'42{np.NAMESPACE},["number_rollcall_start",{{}},{{}}]'):
            with self.assertRaises(ValueError):
                self.push.handle_packet(bad)
        for close_pkt in ("1", f"41{np.NAMESPACE}", f"41{np.NAMESPACE},"):
            with self.assertRaises(np.ClosedConnection):
                self.push.handle_packet(close_pkt)
        for auth_pkt in (f"44{np.NAMESPACE}", f"44{np.NAMESPACE},"):
            with self.assertRaises(np.AuthRequired):
                self.push.handle_packet(auth_pkt)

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
        delays = []
        for _ in range(6):
            self.push._failure(ConnectionError("network blip"))
            delays.append(self.push._retry_until - self.now)
            self.advance(delays[-1])
        self.assertEqual(delays, [30, 60, 120, 240, 300, 300])
        self.assertEqual(self.push.get_code(42, 7), "0123")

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
        with patch.object(np.socket, "getaddrinfo", return_value=[(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("192.0.2.1", 443))]) as dns, \
             patch.object(np.socket, "socket", return_value=raw), \
             patch.object(np.ssl, "create_default_context", return_value=context):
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
        with patch.object(np.ssl, "create_default_context", side_effect=[FileNotFoundError("missing cert.pem"), fallback_ctx]) as create_ctx:
            self.assertIs(np._tls_context(), fallback_ctx)
        self.assertEqual(create_ctx.call_args_list[1].kwargs, {"cafile": np.certifi.where()})

    def test_attempt_uses_session_proxy_without_raw_ipv4_bypass(self):
        session = self.provider()
        profile_resp = MagicMock(status_code=200, headers={"Content-Type": "application/json"},
                                 content=json.dumps({"id": 81, "name": "Test"}).encode("utf-8"))
        ws = MagicMock(handshake_response=None)
        ws.getstatus.return_value = 101
        packets = iter(['0{"sid":"PRIVATE_SID_TEST"}', f"40{np.NAMESPACE},", self.packet(), ""])
        ws.recv.side_effect = lambda: next(packets)
        self.push._provider = lambda: session
        with clean_proxy_env({"HTTPS_PROXY": "http://proxyuser:PROXY_SECRET_TEST@127.0.0.1:7890", "NO_PROXY": "localhost,127.0.0.1"}), \
             patch.object(session, "get") as get_mock, \
             patch.object(np.websocket, "WebSocket", return_value=ws) as ws_cls, \
             patch.object(np, "ipv4_tls_connect") as tls:
            get_mock.return_value.__enter__.return_value = profile_resp
            self.push._attempt(self.push._epoch)

        tls.assert_not_called()
        ssl_ctx = ws_cls.call_args.kwargs["sslopt"]["context"]
        self.assertTrue(ssl_ctx.check_hostname)
        self.assertEqual(ssl_ctx.verify_mode, ssl.CERT_REQUIRED)
        kwargs = ws.connect.call_args.kwargs
        self.assertNotIn("socket", kwargs)
        self.assertEqual((kwargs["http_proxy_host"], kwargs["http_proxy_port"], kwargs["proxy_type"], kwargs["http_proxy_auth"]),
                         ("127.0.0.1", 7890, "http", ("proxyuser", "PROXY_SECRET_TEST")))
        self.assertEqual(self.push.get_code(42, 7), "0123")
        self.assertNotIn("PROXY_SECRET_TEST", json.dumps(self.push.status()))

    def test_no_proxy_or_disabled_trust_env_keeps_direct_path(self):
        session = self.provider()
        with clean_proxy_env({"HTTPS_PROXY": "http://127.0.0.1:7890", "NO_PROXY": np.HOST}):
            self.assertEqual(np._resolve_websocket_proxy(session), {})
        with clean_proxy_env({"HTTPS_PROXY": "http://127.0.0.1:7890", "NO_PROXY": ""}):
            session.trust_env = False
            self.assertEqual(np._resolve_websocket_proxy(session), {})

    def fake_transport(self, profile_id=81, status=200):
        session, response, ws = MagicMock(), MagicMock(), MagicMock(handshake_response=None)
        response.status_code, response.headers = status, {"Content-Type": "application/json"}
        response.content = json.dumps({"id": profile_id, "name": "PRIVATE_PROFILE_TEST"}).encode()
        session.get.return_value.__enter__.return_value = response
        session.prepare_request.return_value.headers = {"Cookie": "synthetic=COOKIE_TEST_ONLY"}
        ws.getstatus.return_value = 101
        return session, response, ws

    def test_attempt_lifecycle_and_profile_identity_check(self):
        session, _, ws = self.fake_transport(profile_id=81)
        packets = iter(['0{"sid":"PRIVATE_SID_TEST"}', f'42{np.NAMESPACE},["entered_time_table"]', f"40{np.NAMESPACE},", self.packet(), ""])
        ws.recv.side_effect = lambda: next(packets)
        self.push._provider = lambda: session
        with patch.object(np.websocket, "WebSocket", return_value=ws), patch.object(np, "ipv4_tls_connect", return_value=MagicMock()):
            self.push._attempt(self.push._epoch)
        session.get.assert_called_once_with(f"{np.network.BASE_URL}/api/profile", allow_redirects=False, timeout=(5, 10))
        self.assertEqual((ws.connect.call_args.args, ws.connect.call_args.kwargs["redirect_limit"]), ((np.SOCKET_URL,), 0))
        self.assertEqual((self.push.status()["namespace_connections"], self.push.get_code(42, 7)), (1, "0123"))
        ws.close.assert_called_once_with(timeout=1)
        session.close.assert_called_once()

        bad_push = self.make_push(expected_student_id=81)
        bad_push._provider = lambda: self.fake_transport(profile_id=82)[0]
        with patch.object(np, "ipv4_tls_connect") as tls:
            bad_push._attempt(bad_push._epoch)
        tls.assert_not_called()
        self.assertTrue(bad_push.status()["auth_refresh_required"])
        bad_push.close()

    def test_refresh_session_replaces_provider_and_recovers_after_auth_required(self):
        stale_session, _, _ = self.fake_transport(profile_id=81, status=302)
        fresh_session, _, ws = self.fake_transport(profile_id=81, status=200)
        packets = iter(['0{"sid":"PRIVATE_SID_TEST"}', f"40{np.NAMESPACE},", self.packet(), ""])
        ws.recv.side_effect = lambda: next(packets)

        stale_provider = Mock(return_value=stale_session)
        fresh_provider = Mock(return_value=fresh_session)
        self.push._provider = stale_provider
        self.push._attempt(self.push._epoch)
        self.assertTrue(self.push.status()["auth_refresh_required"])
        stale_provider.assert_called_once()

        self.push.refresh_session(session_provider=fresh_provider)
        self.assertFalse(self.push.status()["auth_refresh_required"])
        self.assertEqual(self.push.status()["stage"], "refreshing_session")
        with patch.object(np.websocket, "WebSocket", return_value=ws), patch.object(
            np, "ipv4_tls_connect", return_value=MagicMock()
        ):
            self.push._attempt(self.push._epoch)
        stale_provider.assert_called_once()
        fresh_provider.assert_called_once()
        self.assertEqual(self.push.get_code(42, 7), "0123")

    def test_heartbeat_timeout_sends_namespace_leave_and_backs_off(self):
        session, _, ws = self.fake_transport(profile_id=81)
        step = [0]

        def recv():
            step[0] += 1
            if step[0] == 1:
                return '0{"pingInterval":25000,"pingTimeout":20000}'
            if step[0] == 2:
                return f"40{np.NAMESPACE},"
            self.mono += 60
            raise np.websocket.WebSocketTimeoutException("idle")

        ws.recv.side_effect = recv
        self.push._provider = lambda: session
        with patch.object(np.websocket, "WebSocket", return_value=ws), patch.object(
            np, "ipv4_tls_connect", return_value=MagicMock()
        ):
            self.push._attempt(self.push._epoch)

        self.assertEqual(self.push.status()["last_error_type"], "TimeoutError")
        self.assertEqual(self.push.status()["retry_seconds"], 30)
        sent = [call.args[0] for call in ws.send.call_args_list]
        self.assertEqual(sent, [f"40{np.NAMESPACE},", f"41{np.NAMESPACE},"])
        ws.close.assert_called_once_with(timeout=1)

    def test_background_thread_start_abort_on_close_and_restart_guard(self):
        session, _, ws = self.fake_transport(profile_id=81)
        entered, aborted = threading.Event(), threading.Event()

        def blocking_recv():
            entered.set()
            aborted.wait(2)
            raise np.ClosedConnection()

        ws.recv.side_effect = blocking_recv
        ws.abort.side_effect = aborted.set
        self.push._provider = lambda: session
        with patch.object(np.websocket, "WebSocket", return_value=ws), patch.object(
            np, "ipv4_tls_connect", return_value=MagicMock()
        ):
            self.push.start()
            self.push.start()  # idempotent while running
            self.assertTrue(entered.wait(2))
            self.assertTrue(self.push.status()["running"])
            self.push.close()
        ws.abort.assert_called()
        self.assertFalse(self.push.status()["running"])
        self.assertEqual(self.push.status()["stage"], "stopped")
        with self.assertRaises(RuntimeError):
            self.push.start()


class NumberPushIntegrationTests(unittest.TestCase):
    def seeded_push(self, rollcall_id=42, course_id=7, code="0026"):
        push = make_authenticated_push()
        push.handle_packet(f'42{np.NAMESPACE},["number_rollcall_start",{{"course_id":{course_id},"rollcall_id":{rollcall_id},"number_code":"{code}"}}]')
        return push

    def test_send_code_prefers_push_preserves_leading_zero_and_discards(self):
        push, session = self.seeded_push(), Mock(headers={})
        session.put.return_value.status_code = 200
        with patch.object(verify.tui, "log_and_print"), patch.object(verify.time, "sleep"):
            self.assertTrue(verify.send_code(session, 42, number_push=push, course_id=7))
        session.get.assert_not_called()
        self.assertEqual(session.put.call_args.kwargs["json"]["numberCode"], "0026")
        self.assertIsNone(push.get_code(42, 7))
        self.assertTrue(push.is_discarded(42, 7))

    def test_send_code_without_matching_push_code_never_queries_http(self):
        cases = (("none", None), ("empty", make_authenticated_push()), ("other_id", self.seeded_push(rollcall_id=41, code="9999")))
        for label, push in cases:
            with self.subTest(case=label), patch.object(verify.tui, "log_and_print"):
                session = Mock(headers={})
                self.assertFalse(verify.send_code(session, 42, number_push=push, course_id=7))
                session.get.assert_not_called()
                session.put.assert_not_called()

    def test_stop_event_during_wait_cancels_submission(self):
        push, session = self.seeded_push(), Mock(headers={})

        def before_submit(code):
            self.assertEqual(code, "0026")
            push.handle_packet(f'42{np.NAMESPACE},["instructor_stop_rollcall",{{"course_id":7,"rollcall_id":42}}]')
            return True

        with patch.object(verify.tui, "log_and_print"):
            self.assertFalse(verify.send_code(session, 42, before_submit=before_submit, number_push=push, course_id=7))
        session.put.assert_not_called()

    def test_wait_timeout_keeps_push_code_for_next_round(self):
        push, session = self.seeded_push(), Mock(headers={})
        with patch.object(verify.tui, "log_and_print"):
            self.assertFalse(verify.send_code(session, 42, before_submit=lambda _: False, number_push=push, course_id=7))
        session.put.assert_not_called()
        self.assertEqual(push.get_code(42, 7), "0026")

    def test_handler_discards_push_code_when_already_answered(self):
        push = self.seeded_push()
        with patch.object(handler.tui, "log_and_print"):
            result = handler.process_rollcalls({"rollcalls": [rollcall(status="on_call_fine")]}, Mock(), number_push=push)
        self.assertEqual(len(result["rollcalls"]), 1)
        self.assertIsNone(push.get_code(42, 7))
        self.assertTrue(push.is_discarded(42, 7))

    def test_monitor_starts_wakes_and_closes_number_push(self):
        fake_push, captured_wake, sleep_calls = make_fake_push(), {}, 0

        def make_fake_push_cb(sess, profile=None, wake_event=None):
            captured_wake["event"] = wake_event
            return fake_push

        def fake_sleep(seconds):
            nonlocal sleep_calls
            sleep_calls += 1
            if sleep_calls == 2:
                captured_wake["event"].set()

        res = run_monitor(
            self,
            [make_response({"rollcalls": []}), make_response({"rollcalls": [rollcall()]}), KeyboardInterrupt()],
            interval=60, verify_session={"id": 81, "name": "Test"},
            number_push=make_fake_push_cb, sleep_side_effect=fake_sleep,
            process=lambda *args, **kwargs: {"rollcalls": []},
        )
        self.assertEqual((res.code, res.session.get.call_count), (0, 3))
        fake_push.start.assert_called_once()
        fake_push.close.assert_called_once()
        res.handler.assert_called_once()
        self.assertIs(res.handler.call_args.kwargs["number_push"], fake_push)

    def test_wait_timeout_requeries_same_rollcall_and_fetches_a_fresh_code(self):
        data = {"rollcalls": [rollcall()]}
        # Round 1 reads "1234" then times out before submit; Round 2 reads "5678" before and after wait.
        fake_push = make_fake_push(code=["1234", "5678", "5678"])
        with patch.object(handler.time, "monotonic", side_effect=lambda: monitor.time.time()), \
             patch.object(handler, "_fetch_attendance", side_effect=[(0, 20)] * 60 + [(20, 20)]), \
             patch.object(handler.tui, "log_and_print"), \
             patch.object(verify, "submit_number_code", return_value=True) as submit:
            res = run_monitor(
                self, [make_response(data), make_response(data), KeyboardInterrupt()],
                process=handler.process_rollcalls, number_push=fake_push,
            )
        self.assertEqual((res.code, res.session.get.call_count, res.handler.call_count, fake_push.get_code.call_count), (0, 3, 2, 3))
        submit.assert_called_once()
        self.assertEqual(submit.call_args.args[2], "5678")

    def _auth_refresh_push(self):
        state, captured = {"required": True}, {}
        push = Mock()
        push.status.side_effect = lambda: (
            {"namespace_connected": False, "auth_refresh_required": True, "stage": "waiting_session_refresh", "retry_seconds": 0}
            if state["required"]
            else {"namespace_connected": True, "auth_refresh_required": False, "stage": "observing", "retry_seconds": 0}
        )

        def on_refresh(**kwargs):
            state["required"] = False
            captured.update(kwargs)

        push.refresh_session.side_effect = on_refresh
        return push, captured

    def test_monitor_refreshes_session_when_push_requires_auth(self):
        stale_session = Mock()
        fresh_session = Mock()
        fresh_session.cookies = requests.cookies.RequestsCookieJar()
        fresh_session.cookies.set("session", "FRESH_COOKIE", domain=np.HOST)
        fresh_session.get.side_effect = [make_response({"rollcalls": []}), KeyboardInterrupt()]
        fake_push, captured = self._auth_refresh_push()

        res = run_monitor(
            self, session=stale_session, interval=10,
            verify_session={"id": 81, "name": "Test"},
            xmulogin=fresh_session, number_push=fake_push,
        )
        self.assertEqual(res.code, 0)
        res.login.assert_called_once_with(type=3, username="test", password="unused")
        res.save.assert_called_once_with(fresh_session, 1)
        stale_session.close.assert_called_once()
        stale_session.get.assert_not_called()
        self.assertEqual(fresh_session.get.call_count, 2)
        fake_push.refresh_session.assert_called_once()
        cloned = captured["session_provider"]()
        self.assertEqual(cloned.cookies.get("session"), "FRESH_COOKIE")
        cloned.close()

    def test_monitor_respects_cooldown_when_push_session_refresh_fails(self):
        initial_session = Mock()
        initial_session.get.return_value = make_response({"rollcalls": []})
        fresh_session = Mock()
        fresh_session.cookies = requests.cookies.RequestsCookieJar()
        fresh_session.cookies.set("session", "RECOVERED_COOKIE", domain=np.HOST)
        fake_push, _ = self._auth_refresh_push()

        login_calls, counts_per_tick = [], []

        def fake_login(**kwargs):
            login_calls.append(kwargs)
            if len(login_calls) == 1:
                raise requests.Timeout("cas temporarily unavailable")
            return fresh_session

        def step_sleep(seconds):
            if seconds == 0.1:
                counts_per_tick.append(len(login_calls))
                if len(counts_per_tick) >= 5:
                    raise KeyboardInterrupt()

        with patch.object(monitor, "PUSH_AUTH_REFRESH_COOLDOWN", 0.25), \
             patch.object(monitor, "xmulogin", side_effect=fake_login), \
             patch.object(monitor, "save_session") as save_mock:
            res = run_monitor(
                self, session=initial_session, interval=60,
                verify_session={"id": 81, "name": "Test"},
                number_push=fake_push, sleep_side_effect=step_sleep,
            )

        self.assertEqual(res.code, 0)
        self.assertEqual((counts_per_tick, len(login_calls)), ([0, 1, 1, 1, 2], 2))
        save_mock.assert_called_once_with(fresh_session, 1)
        fake_push.refresh_session.assert_called_once()
        initial_session.close.assert_called_once()

    def test_refresh_push_session_captures_and_sanitizes_xmulogin_output(self):
        account = {"id": 1, "username": "20260001", "password": "SUPER_SECRET_PASSWORD"}
        current_session, fake_push = Mock(), Mock()

        def noisy_failed_login(**_):
            print("数字化教学平台登录失败: KeyError('location') for 20260001 SUPER_SECRET_PASSWORD ?code=OAUTH_CODE_123")
            print("proxy http://puser:ppass@127.0.0.1:7890", file=sys.stderr)
            return None

        outer_out, outer_err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(outer_out), contextlib.redirect_stderr(outer_err), \
             patch.object(monitor, "xmulogin", side_effect=noisy_failed_login), \
             patch.object(monitor.logger, "warning") as warn_mock:
            session_after, ok = monitor._refresh_push_session(account, current_session, fake_push)

        self.assertFalse(ok)
        self.assertIs(session_after, current_session)
        self.assertEqual((outer_out.getvalue(), outer_err.getvalue()), ("", ""))
        fake_push.refresh_session.assert_not_called()
        warn_mock.assert_called_once()
        logged = warn_mock.call_args.args[0] % warn_mock.call_args.args[1:]
        self.assertIn("数字化教学平台登录失败", logged)
        for secret in ("20260001", "SUPER_SECRET_PASSWORD", "OAUTH_CODE_123", "puser", "ppass"):
            self.assertNotIn(secret, logged)


if __name__ == "__main__":
    unittest.main()
