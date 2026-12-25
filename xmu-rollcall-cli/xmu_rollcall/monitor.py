import contextlib
import io
import re
import time
import sys
import threading
import requests
import logging
from xmulogin import xmulogin
from . import network, tui
from rich.live import Live
from .logging_config import setup_logging
from .network import REQUEST_TIMEOUT, RETRY_INITIAL_DELAY, RETRY_MAX_DELAY, RETRY_MAX_ATTEMPTS, is_retryable
from .number_push import NumberPush, clone_session_cookies, has_session_cookies
from .utils import save_session, load_session, verify_session
from .rollcall_handler import process_rollcalls
from .config import load_config, has_saved_session, get_interval, DEFAULT_INTERVAL, get_disable_monitor_retry
from .tui import Colors

logger = logging.getLogger(__name__)

interval = DEFAULT_INTERVAL
PUSH_AUTH_REFRESH_COOLDOWN = 300


def _load_monitor_settings():
    """Load monitor polling interval and error handling from config."""
    config = load_config()
    return get_interval(config), get_disable_monitor_retry(config)

def clear_screen():
    if tui.console.is_terminal:
        tui.console.clear()


def center_text(text, width=None):
    width = tui.console.width if width is None else width
    return "\n".join(
        " " * max(0, (width - tui.Text.from_ansi(line).cell_len) // 2) + line
        for line in text.split("\n")
    )


def print_banner():
    tui.console.print(tui.frame(tui.Text("Preparing your account and saved session."), "Initialization"))


def print_separator(char="─"):
    tui.console.rule(style="bright_black")


def format_time(seconds):
    """格式化时间显示"""
    hours = seconds // 3600
    minutes = (seconds % 3600) // 60
    secs = seconds % 60
    if hours > 0:
        return f"{hours}h {minutes}m {secs}s"
    elif minutes > 0:
        return f"{minutes}m {secs}s"
    else:
        return f"{secs}s"

def _create_number_push(session, profile=None, wake_event=None):
    """Create a Socket.IO push listener when the session carries real cookies."""
    if not has_session_cookies(session):
        return None
    expected_student_id = profile.get("id") if isinstance(profile, dict) else None
    return NumberPush(
        lambda: clone_session_cookies(session),
        wake_event=wake_event,
        expected_student_id=expected_student_id,
    )


def _summarize_login_output(text, username="", password="", max_length=240):
    """Return a single-line sanitized summary of captured xmulogin output."""
    summary = " ".join(str(text or "").split())
    if not summary:
        return ""
    for secret in (password, username):
        if secret:
            summary = summary.replace(str(secret), "[REDACTED]")
    summary = re.sub(
        r"(?i)([?&](?:code|access_token|ticket|password|token)=)[^&\s]+",
        r"\1[REDACTED]",
        summary,
    )
    summary = re.sub(
        r"(https?://)([^:@/\s]+):([^@/\s]+)@",
        r"\1[REDACTED]:[REDACTED]@",
        summary,
    )
    if len(summary) > max_length:
        return summary[:max_length] + "..."
    return summary


def _refresh_push_session(account, current_session, number_push):
    """Re-login via CAS and update both monitor and push sessions."""
    username = account["username"]
    password = account["password"]
    account_id = account.get("id", 1)
    logger.info("Number push requested session refresh; attempting re-login")
    captured = io.StringIO()
    try:
        with contextlib.redirect_stdout(captured), contextlib.redirect_stderr(captured):
            refreshed = xmulogin(type=3, username=username, password=password)
    except KeyboardInterrupt:
        raise
    except Exception as exc:
        detail = _summarize_login_output(captured.getvalue(), username, password)
        if detail:
            logger.warning(
                "Session refresh for number push failed (%s: %s); will retry in %ss",
                type(exc).__name__,
                detail,
                PUSH_AUTH_REFRESH_COOLDOWN,
            )
        else:
            logger.warning(
                "Session refresh for number push failed (%s); will retry in %ss",
                type(exc).__name__,
                PUSH_AUTH_REFRESH_COOLDOWN,
            )
        return current_session, False
    if not refreshed:
        detail = _summarize_login_output(captured.getvalue(), username, password)
        if detail:
            logger.warning(
                "Session refresh for number push returned no session (%s); will retry in %ss",
                detail,
                PUSH_AUTH_REFRESH_COOLDOWN,
            )
        else:
            logger.warning(
                "Session refresh for number push returned no session; will retry in %ss",
                PUSH_AUTH_REFRESH_COOLDOWN,
            )
        return current_session, False
    save_session(refreshed, account_id)
    number_push.refresh_session(
        session_provider=lambda s=refreshed: clone_session_cookies(s)
    )
    try:
        current_session.close()
    except Exception:
        pass
    logger.info("Session refreshed for monitor and number push")
    return refreshed, True


def monitor_dashboard(name, start_time, query_count, push_status=None):
    return tui.dashboard(name, time.strftime('%Y-%m-%d %H:%M:%S', time.localtime()),
                         format_time(int(time.time() - start_time)), query_count, interval,
                         push_status=push_status)


def print_login_status(message, is_success=True):
    """打印登录状态"""
    if is_success:
        tui.echo(f"{Colors.OKGREEN}[SUCCESS]{Colors.ENDC} {message}")
        logger.info(f"[SUCCESS] {message}")
    else:
        tui.echo(f"{Colors.FAIL}[FAILED]{Colors.ENDC} {message}")
        logger.warning(f"[FAILED] {message}")


def _report_retry_limit(exc):
    message = f"{type(exc).__name__}: {exc}\nNetwork retry limit reached ({RETRY_MAX_ATTEMPTS} retries). Exiting..."
    logger.error(message)
    tui.console.print(tui.Text(message, style="red"))


def _report_retry(exc, delay, retries):
    message = (f"{type(exc).__name__}: {exc}\n"
               f"Network temporarily unavailable. Retry {retries}/{RETRY_MAX_ATTEMPTS} in {delay}s. Ctrl+C to exit.")
    logger.warning(message)
    tui.console.print(tui.Text(message, style="red"))

def start_monitor(account):
    """启动监控程序"""
    log_file = setup_logging()
    global interval
    interval, disable_monitor_retry = _load_monitor_settings()
    USERNAME = account['username']
    PASSWORD = account['password']
    ACCOUNT_ID = account.get('id', 1)
    ACCOUNT_NAME = account.get('name', '')

    rollcalls_url = f"{network.BASE_URL}/api/radar/rollcalls"
    session = None
    profile = None
    logger.info("Starting monitor for account id=%s name=%s", ACCOUNT_ID, ACCOUNT_NAME or USERNAME)
    logger.info("Log file: %s", log_file)

    clear_screen()
    print_banner()
    tui.echo(f"\n{Colors.BOLD}Initializing XMU Rollcall Bot...{Colors.ENDC}\n")
    print_separator()

    tui.echo(f"\n{Colors.OKCYAN}[Step 1/3]{Colors.ENDC} Checking credentials...")

    if has_saved_session(ACCOUNT_ID):
        tui.echo(f"{Colors.OKCYAN}[Step 2/3]{Colors.ENDC} Found cached session, attempting to restore...")
        session_candidate = requests.Session()
        if load_session(session_candidate, ACCOUNT_ID):
            profile = verify_session(session_candidate)
            if profile:
                session = session_candidate
                print_login_status("Session restored successfully", True)
            else:
                print_login_status("Session expired, will re-login", False)
        else:
            print_login_status("Failed to load session", False)

    if not session:
        tui.echo(f"{Colors.OKCYAN}[Step 2/3]{Colors.ENDC} Logging in with credentials...")
        time.sleep(2)
        session = xmulogin(type=3, username=USERNAME, password=PASSWORD)
        if session:
            save_session(session, ACCOUNT_ID)
            print_login_status("Login successful", True)
        else:
            print_login_status("Login failed. Please check your credentials", False)
            time.sleep(5)
            sys.exit(1)

    tui.echo(f"{Colors.OKCYAN}[Step 3/3]{Colors.ENDC} Fetching user profile...")
    tui.echo(f"Welcome, {ACCOUNT_NAME}")

    tui.echo(f"\n{Colors.OKGREEN}{Colors.BOLD}Initialization complete{Colors.ENDC}")
    tui.echo(f"\n{Colors.GRAY}Starting monitor in 3 seconds...{Colors.ENDC}")
    time.sleep(3)

    temp_data = {'rollcalls': []}
    query_count = 0
    start_time = time.time()
    push_wake = threading.Event()
    number_push = _create_number_push(session, profile=profile, wake_event=push_wake)
    if number_push is not None:
        number_push.start()

    def current_push_status():
        return number_push.status() if number_push is not None else None

    clear_screen()
    live = Live(monitor_dashboard(ACCOUNT_NAME, start_time, query_count, current_push_status()),
                console=tui.console, auto_refresh=False)
    live.start(refresh=True)
    last_display_second = -1
    _last_query_time = -interval # 进入循环时立即查询一次
    last_push_auth_refresh = None
    retry_delay = RETRY_INITIAL_DELAY
    retries = 0
    recovering = False

    try:
        while True:
            try:
                time.sleep(0.1)
            except KeyboardInterrupt:
                raise

            try:
                current_time = time.time()
                elapsed = int(current_time - start_time)
                push_status = current_push_status()

                if (
                    not recovering
                    and number_push is not None
                    and isinstance(push_status, dict)
                    and push_status.get("auth_refresh_required")
                    and (
                        last_push_auth_refresh is None
                        or current_time - last_push_auth_refresh >= PUSH_AUTH_REFRESH_COOLDOWN
                    )
                ):
                    last_push_auth_refresh = current_time
                    session, _ = _refresh_push_session(account, session, number_push)
                    push_status = current_push_status()
                    live.update(
                        monitor_dashboard(ACCOUNT_NAME, start_time, query_count, push_status),
                        refresh=True,
                    )
                    last_display_second = elapsed

                if not recovering and elapsed != last_display_second:
                    last_display_second = elapsed
                    live.update(monitor_dashboard(ACCOUNT_NAME, start_time, query_count, push_status), refresh=True)

                woke = push_wake.is_set() and not recovering
                if woke:
                    push_wake.clear()
                    logger.info("Waking monitor immediately after number push event")

                if woke or elapsed > _last_query_time + interval - 1:
                    _last_query_time = elapsed
                    response = session.get(rollcalls_url, headers=network.BROWSER_HEADERS, timeout=REQUEST_TIMEOUT)
                    response.raise_for_status()
                    data = response.json()
                    query_count += 1
                    logger.debug(
                        "Polled rollcalls: count=%s query=%s woke=%s",
                        len(data.get("rollcalls") or []),
                        query_count,
                        woke,
                    )

                    if recovering:
                        logger.info("Network recovered; monitoring resumed")
                        clear_screen()
                        live.update(monitor_dashboard(ACCOUNT_NAME, start_time, query_count, current_push_status()))
                        live.start(refresh=True)
                        recovering = False
                    else:
                        live.update(monitor_dashboard(ACCOUNT_NAME, start_time, query_count, current_push_status()), refresh=True)

                    if temp_data != data:
                        if len(data['rollcalls']) > 0:
                            logger.info("New rollcall detected: count=%s", len(data['rollcalls']))
                            live.stop()
                            clear_screen()
                            with tui.rollcall_activity(
                                ACCOUNT_NAME or USERNAME,
                                format_time(int(time.time() - start_time)), query_count, interval,
                            ):
                                if number_push is not None:
                                    temp_data = process_rollcalls(data, session, account, number_push=number_push)
                                else:
                                    temp_data = process_rollcalls(data, session, account)
                                time.sleep(3)
                            clear_screen()
                            live.update(monitor_dashboard(ACCOUNT_NAME, start_time, query_count, current_push_status()))
                            live.start(refresh=True)
                        else:
                            temp_data = data
                    retry_delay = RETRY_INITIAL_DELAY
                    retries = 0
            except KeyboardInterrupt:
                raise
            except Exception as e:
                if not disable_monitor_retry and is_retryable(e):
                    live.stop()
                    clear_screen()
                    if retries >= RETRY_MAX_ATTEMPTS:
                        _report_retry_limit(e)
                        sys.exit(1)
                    retries += 1
                    _report_retry(e, retry_delay, retries)
                    # Re-fetch authoritative state before any further submission.
                    temp_data = {'rollcalls': []}
                    recovering = True
                    time.sleep(retry_delay)
                    retry_delay = min(retry_delay * 2, RETRY_MAX_DELAY)
                    _last_query_time = -interval
                    continue
                live.stop()
                logger.exception("Monitor exited because of an error: %s", str(e))
                clear_screen()
                tui.echo(f"\n{center_text(f'{Colors.FAIL}{Colors.BOLD}Error occurred:{Colors.ENDC} {str(e)}')}")
                tui.echo(f"{center_text(f'{Colors.GRAY}Exiting...{Colors.ENDC}')}\n")
                sys.exit(1)
    except KeyboardInterrupt:
        live.stop()
        logger.info(
            "Monitor stopped by user. queries=%s running_time=%s",
            query_count,
            format_time(int(time.time() - start_time)),
        )
        clear_screen()
        tui.echo(f"\n{center_text(f'{Colors.WARNING}Shutting down gracefully...{Colors.ENDC}')}")
        tui.echo(f"{center_text(f'{Colors.GRAY}Total queries performed: {query_count}{Colors.ENDC}')}")
        tui.echo(f"{center_text(f'{Colors.GRAY}Total running time: {format_time(int(time.time() - start_time))}{Colors.ENDC}')}")
        tui.echo(f"\n{center_text(f'{Colors.OKGREEN}Goodbye{Colors.ENDC}')}\n")
        sys.exit(0)

    finally:
        if number_push is not None:
            number_push.close()
        live.stop()
