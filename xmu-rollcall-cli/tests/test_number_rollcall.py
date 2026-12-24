import unittest
from unittest.mock import Mock, patch

import requests

from xmu_rollcall import number_push as np, verify


def make_push():
    push = np.NumberPush(lambda: None)
    with push._lock:
        push._adopt_student_locked("81")
        push._authenticated = True
    return push


class NumberRollcallTests(unittest.TestCase):
    def test_submits_pushed_code_and_preserves_leading_zero_without_http_lookup(self):
        push = make_push()
        push.handle_packet(
            f'42{np.NAMESPACE},["number_rollcall_start",{{"course_id":113897,"rollcall_id":446055,"number_code":"0026"}}]'
        )
        session = Mock()
        session.headers = {}
        session.put.return_value.status_code = 200
        with patch.object(verify.tui, "log_and_print"), patch.object(verify.time, "sleep"):
            self.assertTrue(verify.send_code(session, 446055, number_push=push, course_id=113897))
        session.get.assert_not_called()
        self.assertEqual(session.put.call_args.kwargs["json"]["numberCode"], "0026")

    def test_missing_listener_or_code_never_queries_http_or_submits(self):
        for push in (None, make_push()):
            with self.subTest(has_push=push is not None), patch.object(verify.tui, "log_and_print"):
                session = Mock()
                session.headers = {}
                self.assertFalse(verify.send_code(session, 446055, number_push=push, course_id=113897))
                session.get.assert_not_called()
                session.put.assert_not_called()

    def test_other_rollcall_code_is_never_submitted(self):
        push = make_push()
        push.handle_packet(
            f'42{np.NAMESPACE},["number_rollcall_start",{{"course_id":113897,"rollcall_id":446054,"number_code":"9999"}}]'
        )
        session = Mock()
        session.headers = {}
        with patch.object(verify.tui, "log_and_print"):
            self.assertFalse(verify.send_code(session, 446055, number_push=push, course_id=113897))
        session.get.assert_not_called()
        session.put.assert_not_called()

    def test_retryable_submit_errors_reach_monitor(self):
        for status in (429, 503):
            with self.subTest(status=status):
                resp = requests.Response()
                resp.status_code = status
                resp.url = "https://lnt.xmu.edu.cn/api/rollcall/446055/answer_number_rollcall"
                session = Mock()
                session.headers = {}
                session.put.return_value = resp
                with self.assertRaises(requests.HTTPError):
                    verify.submit_number_code(session, 446055, "0026")
