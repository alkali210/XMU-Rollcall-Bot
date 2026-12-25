"""Shared factories and harness helpers for offline unit and integration tests."""

from contextlib import ExitStack, contextmanager
import io
import json
import os
from types import SimpleNamespace
from unittest.mock import Mock, patch

import requests
from rich.cells import cell_len
from rich.console import Console

from xmu_rollcall import monitor, number_push as np, tui

UNSET = object()
_DEFAULT_PROFILE = object()
_PROXY_KEYS = tuple(
    key for name in ("http_proxy", "https_proxy", "all_proxy", "no_proxy") for key in (name, name.upper())
)


def rollcall(**changes):
    return {
        "course_id": 7, "course_title": "高等数学[red]", "created_by_name": "陈老师",
        "department_name": "数学学院", "is_expired": False, "is_number": True,
        "is_radar": False, "rollcall_id": 42, "rollcall_status": "absent",
        "scored": False, "status": "absent", **changes,
    }


def make_response(data=None, status=200, *, real=False, content=None, url=None):
    if real or content is not None or url is not None:
        resp = requests.Response()
        resp.status_code, resp.encoding = status, "utf-8"
        raw = content if content is not None else (json.dumps(data) if data is not None else "{}")
        resp._content = raw.encode("utf-8") if isinstance(raw, str) else raw
        if url is not None:
            resp.url = url
        return resp
    result = Mock(status_code=status)
    result.json.return_value = {"rollcalls": []} if data is None else data
    if status >= 400:
        result.raise_for_status.side_effect = requests.HTTPError(response=result)
    return result


def make_authenticated_push(provider=None, student_id="81", **kwargs):
    push = np.NumberPush(provider or (lambda: None), **kwargs)
    with push._lock:
        push._adopt_student_locked(student_id)
        push._authenticated = True
    return push


def make_fake_push(code="0026", *, discarded=False, status=None):
    push = Mock()
    push.status.return_value = (
        {"namespace_connected": True, "stage": "observing", "retry_seconds": 0}
        if status is None else dict(status)
    )
    push.is_discarded.return_value = discarded
    if isinstance(code, list):
        push.get_code.side_effect = code
    else:
        push.get_code.return_value = code
    return push


@contextmanager
def clean_proxy_env(overrides=None):
    with patch.dict(os.environ, {}, clear=False):
        for key in _PROXY_KEYS:
            os.environ.pop(key, None)
        if overrides:
            os.environ.update(overrides)
        yield


def render_at_width(test_case, width, render_fn):
    output = io.StringIO()
    console = Console(file=output, width=width, color_system=None)
    with patch.object(tui, "console", console):
        render_fn(console)
    text = output.getvalue()
    test_case.assertTrue(all(cell_len(line) <= width for line in text.splitlines()))
    return text


def run_monitor(
    test_case, outcomes=None, *, session=None, process=None, interrupt_delay=None,
    interval=10, disable_retry=False, terminal_output=None, has_saved_session=True,
    verify_session=_DEFAULT_PROFILE, xmulogin=UNSET, number_push=UNSET,
    sleep_side_effect=None, expect_exit=True,
):
    if verify_session is _DEFAULT_PROFILE:
        verify_session = {"name": "Test"}
    if session is None:
        session = Mock()
        if outcomes is not None:
            session.get.side_effect = outcomes

    clock, sleeps = [1000.0], []

    def default_sleep(seconds):
        sleeps.append(seconds)
        if seconds == interrupt_delay:
            raise KeyboardInterrupt
        clock[0] += max(seconds, 1)

    if callable(sleep_side_effect):
        def effective_sleep(seconds):
            sleeps.append(seconds)
            clock[0] += seconds
            return sleep_side_effect(seconds)
    else:
        effective_sleep = sleep_side_effect if sleep_side_effect is not None else default_sleep

    with ExitStack() as stack:
        for name, value in (
            ("setup_logging", None), ("_load_monitor_settings", (interval, disable_retry)),
            ("has_saved_session", has_saved_session), ("load_session", True),
        ):
            stack.enter_context(patch.object(monitor, name, return_value=value))
        verify_mock = None
        if verify_session is not UNSET:
            kw = {"side_effect": verify_session} if isinstance(verify_session, BaseException) else {"return_value": verify_session}
            verify_mock = stack.enter_context(patch.object(monitor, "verify_session", **kw))
        if terminal_output is None:
            stack.enter_context(patch.object(monitor, "clear_screen"))
        stack.enter_context(patch.object(monitor.requests, "Session", return_value=session))
        stack.enter_context(patch.object(monitor.time, "time", side_effect=lambda: clock[0]))
        stack.enter_context(patch.object(monitor.time, "sleep", side_effect=effective_sleep))
        for level in ("exception", "warning", "error"):
            stack.enter_context(patch.object(monitor.logger, level))
        live = stack.enter_context(patch.object(monitor, "Live")).return_value if terminal_output is None else None
        output = terminal_output if terminal_output is not None else io.StringIO()
        stack.enter_context(patch.object(monitor.tui, "console", Console(
            file=output, force_terminal=terminal_output is not None, legacy_windows=False,
            _environ={"TERM": "xterm-256color"},
        )))
        stack.enter_context(patch.object(monitor.tui, "echo"))
        login_mock = save_mock = None
        if xmulogin is not UNSET:
            kw = {"side_effect": xmulogin} if isinstance(xmulogin, BaseException) else {"return_value": xmulogin}
            login_mock = stack.enter_context(patch.object(monitor, "xmulogin", **kw))
            save_mock = stack.enter_context(patch.object(monitor, "save_session"))
        if number_push is not UNSET:
            kw = {"side_effect": number_push} if callable(number_push) and not isinstance(number_push, Mock) else {"return_value": number_push}
            stack.enter_context(patch.object(monitor, "_create_number_push", **kw))
        handler = (
            stack.enter_context(patch.object(monitor, "process_rollcalls", side_effect=process))
            if (process is not None or verify_session is not UNSET) else None
        )
        acct = {"id": 1, "username": "test", "password": "unused", "name": "Test"}
        if expect_exit:
            with test_case.assertRaises(SystemExit) as stopped:
                monitor.start_monitor(acct)
            code = stopped.exception.code
        else:
            monitor.start_monitor(acct)
            code = None

    if live is not None:
        live.stop.assert_called()
    return SimpleNamespace(
        code=code, sleeps=sleeps, session=session, handler=handler, output=output.getvalue(),
        live=live, login=login_mock, save=save_mock, verify=verify_mock,
    )
