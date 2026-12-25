"""Passive Socket.IO listener for TronClass number-rollcall push events.

Connects to ``wss://<host>/socket.io/?EIO=4&transport=websocket`` and joins the
``/schoolTimeTable`` namespace using the authenticated session cookies.  Only
Engine.IO pong and namespace join/leave frames are ever sent outbound; this
module never submits attendance and never exposes raw codes, cookies, or SIDs
in status snapshots or logs.
"""
from __future__ import annotations

import copy
from datetime import timezone
from email.utils import parsedate_to_datetime
import json
import logging
import math
import re
import socket
import ssl
import threading
import time
from urllib.parse import unquote, urlparse, urlsplit

try:
    import certifi
except ImportError:  # pragma: no cover
    certifi = None
import requests
import websocket

from . import network

logger = logging.getLogger(__name__)

HOST = urlparse(network.BASE_URL).hostname or "lnt.xmu.edu.cn"
SOCKET_URL = f"wss://{HOST}/socket.io/?EIO=4&transport=websocket"
NAMESPACE = "/schoolTimeTable"
TTL = 1800
MAX_CANDIDATES = 10
MAX_TOMBSTONES = 100
MAX_PACKET = 262144
MAX_DEADLINE = 253402214400.0
OUTBOUND = frozenset({"3", f"40{NAMESPACE},", f"41{NAMESPACE},"})

_ID_RE = re.compile(r"[1-9][0-9]{0,19}")
_CODE_RE = re.compile(r"[0-9]{4}")


def identifier(value) -> str | None:
    """Return canonical positive integer ID text, or None if invalid."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    text = str(value)
    return text if _ID_RE.fullmatch(text) else None


def is_valid_number_code(value) -> bool:
    """Return True only for a strict 4-digit ASCII string (preserving leading zeros)."""
    return isinstance(value, str) and _CODE_RE.fullmatch(value) is not None


def _strict_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("DuplicateJSONKey")
        result[key] = value
    return result


def strict_json(value):
    """Parse JSON while rejecting duplicate keys and NaN/Infinity constants."""
    def invalid_constant(_):
        raise ValueError("InvalidJSONConstant")

    return json.loads(value, object_pairs_hook=_strict_object, parse_constant=invalid_constant)


def finite_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def retry_after(value, now: float) -> float:
    """Compute a rate-limit retry deadline from a Retry-After header value."""
    deadline = now + 300
    if not isinstance(value, str):
        return deadline
    try:
        text = value.strip()
        if re.fullmatch(r"[0-9]+", text):
            seconds = MAX_DEADLINE if len(text) > 12 else int(text)
            parsed = min(MAX_DEADLINE, now + seconds)
        else:
            parsed_date = parsedate_to_datetime(text)
            if parsed_date.tzinfo is None:
                parsed_date = parsed_date.replace(tzinfo=timezone.utc)
            parsed = parsed_date.timestamp()
        return min(MAX_DEADLINE, max(deadline, parsed))
    except (ValueError, TypeError, OverflowError):
        return deadline


def send_protocol(connection, packet: str) -> None:
    """Send only allowlisted Engine.IO / Socket.IO control frames."""
    if packet not in OUTBOUND:
        raise ValueError("OutboundPacketNotAllowed")
    connection.send(packet)


def has_session_cookies(session) -> bool:
    """Return True when *session* carries a non-empty RequestsCookieJar."""
    cookies = getattr(session, "cookies", None)
    return isinstance(cookies, requests.cookies.RequestsCookieJar) and len(cookies) > 0


def clone_session_cookies(source_session) -> requests.Session:
    """Create a fresh owned Session with a thread-safe snapshot of cookies."""
    cloned = requests.Session()
    source_cookies = getattr(source_session, "cookies", None)
    if isinstance(source_cookies, requests.cookies.RequestsCookieJar):
        for cookie in list(source_cookies):
            cloned.cookies.set_cookie(copy.copy(cookie))
    return cloned


class Reconnect(Exception):
    pass


class ClosedConnection(Exception):
    pass


class AuthRequired(Exception):
    pass


class ResponseDenied(Exception):
    def __init__(self, status: int, headers=None):
        super().__init__("ResponseDenied")
        self.status_code = status
        self.resp_headers = headers or {}


def _tls_context() -> ssl.SSLContext:
    """Build a verified TLS client context with certifi CA fallback."""
    try:
        context = ssl.create_default_context()
    except (OSError, ssl.SSLError):
        if certifi is None:
            raise
        return ssl.create_default_context(cafile=certifi.where())
    if certifi is not None:
        try:
            stats = context.cert_store_stats()
        except Exception:
            stats = None
        if isinstance(stats, dict) and stats.get("x509_ca", 0) == 0:
            context.load_verify_locations(cafile=certifi.where())
    return context


def _resolve_websocket_proxy(
    session, url: str = f"{network.BASE_URL}/socket.io/"
) -> dict:
    """Return websocket-client proxy kwargs matching *session*'s effective proxy."""
    merge = getattr(session, "merge_environment_settings", None)
    if not callable(merge):
        return {}
    settings = merge(url, {}, None, True, None)
    if not isinstance(settings, dict):
        return {}
    proxies = settings.get("proxies")
    if not isinstance(proxies, dict):
        return {}
    proxy_url = requests.utils.select_proxy(url, proxies)
    if not isinstance(proxy_url, str) or not proxy_url.strip():
        return {}
    raw = proxy_url.strip()
    if "://" not in raw:
        raw = f"http://{raw}"
    parsed = urlsplit(raw)
    scheme = (parsed.scheme or "http").lower()
    host = parsed.hostname
    if not host:
        return {}
    if scheme in {"http", "https"}:
        proxy_type = "http"
        default_port = 443 if scheme == "https" else 80
    elif scheme in {"socks4", "socks4a", "socks5", "socks5h"}:
        proxy_type = scheme
        default_port = 1080
    else:
        return {}
    try:
        port = parsed.port or default_port
    except ValueError:
        return {}
    options: dict = {
        "http_proxy_host": host,
        "http_proxy_port": port,
        "proxy_type": proxy_type,
        "http_no_proxy": ["\x00"],
    }
    if parsed.username is not None:
        options["http_proxy_auth"] = (
            unquote(parsed.username),
            unquote(parsed.password or ""),
        )
    return options


def ipv4_tls_connect(cancelled, host: str = HOST):
    """Open a verified TLS socket preferring IPv4 for this connection."""
    try:
        addresses = socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)
    except OSError:
        addresses = socket.getaddrinfo(host, 443, socket.AF_UNSPEC, socket.SOCK_STREAM)
    error = None
    started = time.monotonic()
    for family, kind, protocol, _, address in addresses[:4]:
        if cancelled():
            raise Reconnect()
        if time.monotonic() - started >= 15:
            break
        raw = socket.socket(family, kind, protocol)
        try:
            raw.settimeout(5)
            raw.connect(address)
            if cancelled():
                raise Reconnect()
            raw.settimeout(5)
            secured = _tls_context().wrap_socket(raw, server_hostname=host)
            if cancelled():
                secured.close()
                raise Reconnect()
            return secured
        except Exception as exc:
            raw.close()
            error = exc
            if isinstance(exc, Reconnect):
                raise
    raise error if error is not None else ConnectionError("TLSConnectionUnavailable")


class NumberPush:
    """Background listener caching live 4-digit rollcall codes in memory."""

    def __init__(
        self,
        session_provider,
        wake_event: threading.Event | None = None,
        expected_student_id=None,
        courses=None,
    ):
        self._provider = session_provider
        self._wake = wake_event or threading.Event()
        self._expected_student_id = identifier(expected_student_id)
        self._courses: set[str] | None = None
        if courses is not None:
            self.set_courses(courses)

        self._lock = threading.RLock()
        self._reconnect = threading.Event()
        self._closed = threading.Event()
        self._thread: threading.Thread | None = None
        self._connection = None

        self._epoch = 0
        self._student_id: str | None = None
        self._candidates: dict[tuple[str, str], dict] = {}
        self._discarded: dict[tuple[str, str], dict] = {}
        self._discarded_rollcalls: dict[str, dict] = {}

        self._clock = time.time
        self._monotonic = time.monotonic
        self._authenticated = False
        self._engine_opened = False
        self._idle_seconds = 70.0
        self._backoff = 30
        self._retry_until = 0.0
        self._retry_mode: str | None = None
        self._stats = {
            "enabled": True,
            "authenticated": False,
            "connected": False,
            "namespace_connected": False,
            "auth_refresh_required": False,
            "stage": "idle",
            "attempts": 0,
            "connections": 0,
            "namespace_connections": 0,
            "candidates_received": 0,
            "pongs_sent": 0,
            "last_error_type": None,
            "profile_http_status": None,
        }

    def set_courses(self, course_ids) -> None:
        """Optionally restrict accepted push events to a specific course set."""
        if course_ids is None:
            with self._lock:
                self._courses = None
            return
        courses = {identifier(value) for value in course_ids}
        if None in courses:
            raise ValueError("InvalidCourseScope")
        with self._lock:
            self._courses = courses
            self._prune_locked()

    def _course_allowed_locked(self, cid: str) -> bool:
        return self._courses is None or cid in self._courses

    def _prune_locked(self) -> None:
        now, monotonic = self._clock(), self._monotonic()
        self._candidates = {
            key: row
            for key, row in self._candidates.items()
            if self._course_allowed_locked(key[0])
            and row["observed"] <= now < row["expires"]
            and monotonic < row["monotonic_expiry"]
        }
        self._discarded = {
            key: row
            for key, row in self._discarded.items()
            if self._course_allowed_locked(key[0]) and monotonic < row["monotonic_expiry"]
        }
        self._discarded_rollcalls = {
            rid: row
            for rid, row in self._discarded_rollcalls.items()
            if monotonic < row["monotonic_expiry"]
        }

    def _adopt_student_locked(self, sid: str) -> None:
        if self._student_id is not None and self._student_id != sid:
            self._candidates.clear()
            self._discarded.clear()
            self._discarded_rollcalls.clear()
        self._student_id = sid

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            if self._closed.is_set():
                raise RuntimeError("ListenerAlreadyClosed")
            self._thread = threading.Thread(
                target=self._run, name="xmu-number-push", daemon=True
            )
            self._thread.start()

    def _abort_connection(self) -> None:
        with self._lock:
            connection = self._connection
        if connection is not None:
            try:
                connection.abort()
            except Exception:
                pass

    def refresh_session(self, expected_student_id=None, session_provider=None) -> None:
        """Invalidate the current connection and reconnect with refreshed cookies."""
        with self._lock:
            self._epoch += 1
            if session_provider is not None:
                self._provider = session_provider
            if expected_student_id is not None:
                self._expected_student_id = identifier(expected_student_id)
            self._authenticated = False
            self._stats.update(
                authenticated=False,
                auth_refresh_required=False,
                stage="refreshing_session",
            )
            if self._retry_mode not in {"rate_limited", "forbidden"}:
                self._retry_until = 0.0
                self._backoff = 30
        self._reconnect.set()
        self._abort_connection()

    def close(self) -> None:
        self._closed.set()
        self._reconnect.set()
        with self._lock:
            self._epoch += 1
            self._authenticated = False
            self._stats.update(authenticated=False, stage="stopping")
        self._abort_connection()
        thread = self._thread
        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=3)
        with self._lock:
            self._stats["stage"] = (
                "stopped" if thread is None or not thread.is_alive() else "stopping"
            )

    def status(self) -> dict:
        """Return sanitized runtime diagnostics without codes, IDs, or cookies."""
        with self._lock:
            self._prune_locked()
            result = dict(self._stats)
            result.update(
                authenticated=self._authenticated,
                running=self._thread is not None and self._thread.is_alive(),
                candidate_count=len(self._candidates),
                retry_seconds=math.ceil(max(0.0, self._retry_until - self._clock())),
            )
            return result

    def get_code(self, rollcall_id, course_id=None) -> str | None:
        """Return a valid cached 4-digit code for this rollcall, or None."""
        rid = identifier(rollcall_id)
        cid = identifier(course_id) if course_id is not None else None
        if rid is None or (course_id is not None and cid is None):
            return None
        with self._lock:
            self._prune_locked()
            if not self._authenticated or self._closed.is_set():
                return None
            if rid in self._discarded_rollcalls:
                return None
            if cid is not None:
                if not self._course_allowed_locked(cid) or (cid, rid) in self._discarded:
                    return None
                item = self._candidates.get((cid, rid))
                return item["number_code"] if item is not None else None
            matches = [
                row
                for key, row in self._candidates.items()
                if key[1] == rid and key not in self._discarded
            ]
            return matches[0]["number_code"] if len(matches) == 1 else None

    def is_discarded(self, rollcall_id, course_id=None) -> bool:
        """Return True when this rollcall was stopped or explicitly discarded."""
        rid = identifier(rollcall_id)
        cid = identifier(course_id) if course_id is not None else None
        if rid is None:
            return False
        with self._lock:
            self._prune_locked()
            if rid in self._discarded_rollcalls:
                return True
            if cid is not None:
                return self._course_allowed_locked(cid) and (cid, rid) in self._discarded
            return any(key[1] == rid for key in self._discarded)

    def discard(self, rollcall_id, course_id=None) -> None:
        """Remove any cached code and record a TTL tombstone to block replays."""
        rid = identifier(rollcall_id)
        cid = identifier(course_id) if course_id is not None else None
        if rid is None:
            return
        with self._lock:
            now, mono = self._clock(), self._monotonic()
            if cid is not None:
                if not self._course_allowed_locked(cid):
                    return
                key = (cid, rid)
                self._candidates.pop(key, None)
                current = self._discarded.get(key)
                if current is None or current["monotonic_expiry"] <= mono:
                    self._discarded[key] = {
                        "expires": now + TTL,
                        "monotonic_expiry": mono + TTL,
                    }
            else:
                for key in [k for k in self._candidates if k[1] == rid]:
                    self._candidates.pop(key, None)
                    current = self._discarded.get(key)
                    if current is None or current["monotonic_expiry"] <= mono:
                        self._discarded[key] = {
                            "expires": now + TTL,
                            "monotonic_expiry": mono + TTL,
                        }
                current = self._discarded_rollcalls.get(rid)
                if current is None or current["monotonic_expiry"] <= mono:
                    self._discarded_rollcalls[rid] = {
                        "expires": now + TTL,
                        "monotonic_expiry": mono + TTL,
                    }
                self._discarded_rollcalls = dict(
                    sorted(
                        self._discarded_rollcalls.items(),
                        key=lambda item: item[1]["monotonic_expiry"],
                        reverse=True,
                    )[:MAX_TOMBSTONES]
                )
            self._discarded = dict(
                sorted(
                    self._discarded.items(),
                    key=lambda item: item[1]["monotonic_expiry"],
                    reverse=True,
                )[:MAX_TOMBSTONES]
            )

    def _cancelled(self, epoch: int) -> bool:
        with self._lock:
            return self._closed.is_set() or self._epoch != epoch

    def _apply_event(self, name: str, body, epoch: int) -> None:
        if name not in {"number_rollcall_start", "instructor_stop_rollcall"}:
            return
        if not isinstance(body, dict):
            logger.info("Number push ignored %s: non-dict payload", name)
            return
        cid = identifier(body.get("course_id"))
        rid = identifier(body.get("rollcall_id"))
        if cid is None or rid is None:
            logger.info("Number push ignored %s: invalid course_id/rollcall_id", name)
            return
        key = (cid, rid)
        with self._lock:
            if self._cancelled(epoch):
                return
            if not self._authenticated:
                logger.info("Number push ignored %s: listener not authenticated", name)
                return
            if not self._course_allowed_locked(cid):
                logger.debug("Number push ignored %s: course outside configured scope", name)
                return
            self._prune_locked()
            if name == "instructor_stop_rollcall":
                logger.info("Number push received instructor_stop_rollcall")
                self.discard(rid, cid)
                self._wake.set()
                return
            code = body.get("number_code")
            if key in self._discarded or rid in self._discarded_rollcalls:
                logger.info("Number push ignored number_rollcall_start: rollcall already discarded")
                return
            if not is_valid_number_code(code):
                kind = "null" if code is None else type(code).__name__
                logger.info("Number push ignored number_rollcall_start: invalid number_code (%s)", kind)
                return
            previous = self._candidates.get(key)
            observed = previous["observed"] if previous else self._clock()
            expires = previous["expires"] if previous else observed + TTL
            self._candidates[key] = {
                "course_id": cid,
                "rollcall_id": rid,
                "number_code": code,
                "observed": observed,
                "expires": expires,
                "monotonic_expiry": (
                    previous["monotonic_expiry"] if previous else self._monotonic() + TTL
                ),
            }
            self._candidates = dict(
                sorted(
                    self._candidates.items(),
                    key=lambda item: item[1]["observed"],
                    reverse=True,
                )[:MAX_CANDIDATES]
            )
            self._stats["candidates_received"] += 1
            logger.info("Number push received number_rollcall_start candidate")
        self._wake.set()

    def handle_packet(self, packet: str, epoch: int | None = None) -> None:
        """Process a single Engine.IO v4 / Socket.IO v4 text frame."""
        if epoch is None:
            with self._lock:
                epoch = self._epoch
        if self._cancelled(epoch):
            raise Reconnect()
        if not isinstance(packet, str) or len(packet.encode("utf-8")) > MAX_PACKET:
            raise ValueError("InvalidPacket")

        if packet.startswith("0"):
            data = strict_json(packet[1:])
            if not isinstance(data, dict):
                raise ValueError("InvalidHandshake")
            interval = data.get("pingInterval", 25000)
            timeout = data.get("pingTimeout", 20000)
            if not finite_number(interval) or not finite_number(timeout) or interval <= 0 or timeout <= 0:
                raise ValueError("InvalidHeartbeat")
            with self._lock:
                if self._engine_opened:
                    return
                self._idle_seconds = max(30.0, min(120.0, (interval + timeout) / 1000.0 + 10.0))
                send_protocol(self._connection, f"40{NAMESPACE},")
                self._engine_opened = True
        elif packet == "2":
            with self._lock:
                send_protocol(self._connection, "3")
                self._stats["pongs_sent"] += 1
                pongs = self._stats["pongs_sent"]
            logger.debug("Number push sent Engine.IO pong (total=%s)", pongs)
        elif packet == f"40{NAMESPACE}" or packet.startswith(f"40{NAMESPACE},"):
            with self._lock:
                if not self._stats["namespace_connected"]:
                    self._stats["namespace_connections"] += 1
                    logger.info("Number push connected to %s namespace", NAMESPACE)
                self._stats.update(
                    namespace_connected=True,
                    stage="observing",
                    last_error_type=None,
                )
        elif packet == f"44{NAMESPACE}" or packet.startswith(f"44{NAMESPACE},"):
            raise AuthRequired()
        elif packet == "1" or packet == f"41{NAMESPACE}" or packet.startswith(f"41{NAMESPACE},"):
            raise ClosedConnection()
        elif packet.startswith(f"42{NAMESPACE},"):
            event = strict_json(packet[len(f"42{NAMESPACE},"):])
            if not isinstance(event, list) or not event or not isinstance(event[0], str):
                raise ValueError("InvalidEvent")
            if event[0] not in {"number_rollcall_start", "instructor_stop_rollcall"}:
                logger.debug("Number push ignored Socket.IO event: %s", event[0])
                return
            if len(event) != 2:
                raise ValueError("InvalidEvent")
            self._apply_event(event[0], event[1], epoch)

    def _deny(self, status: int, headers=None) -> None:
        if status == 401 or 300 <= status < 400:
            raise AuthRequired()
        raise ResponseDenied(status, headers)

    def _failure(self, exc, connection=None, epoch: int | None = None, stable: bool = False) -> None:
        code = getattr(exc, "status_code", None)
        headers = getattr(exc, "resp_headers", {}) or {}
        handshake = getattr(connection, "handshake_response", None)
        if code is None and handshake is not None:
            code = getattr(handshake, "status", None)
            headers = getattr(handshake, "headers", {}) or {}
        with self._lock:
            if epoch is not None and self._cancelled(epoch):
                return
            if stable:
                self._backoff = 30
            self._stats["last_error_type"] = type(exc).__name__
            if isinstance(exc, AuthRequired) or code == 401 or (isinstance(code, int) and 300 <= code < 400):
                self._authenticated = False
                self._stats.update(
                    authenticated=False,
                    auth_refresh_required=True,
                    stage="waiting_session_refresh",
                )
                logger.warning("Number push requires session refresh (%s)", type(exc).__name__)
            elif code == 403:
                self._authenticated = False
                self._retry_until = max(self._retry_until, self._clock() + 300)
                self._retry_mode = "forbidden"
                self._stats.update(authenticated=False, stage="forbidden")
                logger.warning("Number push denied with HTTP 403; backing off 300s")
            elif code == 429:
                value = headers.get("Retry-After", headers.get("retry-after"))
                self._retry_until = max(self._retry_until, retry_after(value, self._clock()))
                self._retry_mode = "rate_limited"
                self._stats["stage"] = "rate_limited"
                logger.warning("Number push rate limited (HTTP 429); backing off")
            else:
                delay = self._backoff
                self._retry_until = max(self._retry_until, self._clock() + delay)
                self._backoff = min(300, self._backoff * 2)
                self._retry_mode = "network_backoff"
                self._stats["stage"] = "network_backoff"
                logger.info("Number push disconnected (%s); retrying in %ss", type(exc).__name__, delay)

    def _attempt(self, epoch: int) -> None:
        session = connection = secured = None
        connected_at = None
        ua = network.USER_AGENT_HEADERS["User-Agent"]
        try:
            with self._lock:
                if self._cancelled(epoch):
                    raise Reconnect()
                provider = self._provider
                self._stats.update(
                    stage="validating_profile",
                    attempts=self._stats["attempts"] + 1,
                    profile_http_status=None,
                )
            session = provider()
            if session is None:
                raise AuthRequired()
            session.verify = True
            session.headers.update({"User-Agent": ua, "Accept": "application/json"})
            if self._cancelled(epoch):
                raise Reconnect()

            with session.get(
                f"{network.BASE_URL}/api/profile",
                allow_redirects=False,
                timeout=(5, 10),
            ) as response:
                with self._lock:
                    self._stats["profile_http_status"] = response.status_code
                if response.status_code != 200:
                    self._deny(response.status_code, response.headers)
                try:
                    if (
                        "json" not in response.headers.get("Content-Type", "").lower()
                        or len(response.content) > MAX_PACKET
                    ):
                        raise ValueError("InvalidProfile")
                    profile = strict_json(response.content)
                    sid = identifier(profile.get("id")) if isinstance(profile, dict) else None
                    if sid is None:
                        raise ValueError("MissingProfileId")
                    with self._lock:
                        expected = self._expected_student_id
                    if expected is not None and sid != expected:
                        raise ValueError("ProfileIdentityMismatch")
                except (ValueError, TypeError, RecursionError):
                    raise AuthRequired() from None

            with self._lock:
                if self._cancelled(epoch):
                    raise Reconnect()
                self._adopt_student_locked(sid)
                self._authenticated = True
                self._stats.update(
                    authenticated=True,
                    auth_refresh_required=False,
                    last_error_type=None,
                    stage="connecting_socket",
                )

            prepared = session.prepare_request(
                requests.Request("GET", f"{network.BASE_URL}/socket.io/")
            )
            cookies = prepared.headers.get("Cookie", "")
            if not cookies or "\r" in cookies or "\n" in cookies:
                raise AuthRequired()

            proxy_options = _resolve_websocket_proxy(
                session, f"{network.BASE_URL}/socket.io/"
            )
            logger.debug(
                "Number push connecting WebSocket via %s",
                "proxy" if proxy_options else "direct",
            )
            if proxy_options:
                connection = websocket.WebSocket(sslopt={"context": _tls_context()})
            else:
                secured = ipv4_tls_connect(lambda: self._cancelled(epoch), host=HOST)
                connection = websocket.WebSocket()
            with self._lock:
                self._connection = connection
            if self._cancelled(epoch):
                raise Reconnect()

            connection.settimeout(10)
            connect_kwargs = {
                "origin": network.BASE_URL,
                "cookie": cookies,
                "header": [f"User-Agent: {ua}"],
                "timeout": 10,
                "redirect_limit": 0,
            }
            if proxy_options:
                connect_kwargs.update(proxy_options)
            else:
                connect_kwargs["socket"] = secured
            connection.connect(SOCKET_URL, **connect_kwargs)
            secured = None
            if connection.getstatus() != 101:
                self._deny(connection.getstatus(), connection.getheaders())

            connection.settimeout(1)
            connected_at = last_packet = self._monotonic()
            with self._lock:
                self._engine_opened = False
                self._stats.update(
                    connected=True,
                    stage="joining_namespace",
                    connections=self._stats["connections"] + 1,
                )

            while not self._cancelled(epoch):
                try:
                    packet = connection.recv()
                except websocket.WebSocketTimeoutException:
                    if self._monotonic() - last_packet > self._idle_seconds:
                        raise TimeoutError("HeartbeatTimeout") from None
                    continue
                if packet == "":
                    raise ClosedConnection()
                last_packet = self._monotonic()
                self.handle_packet(packet, epoch)
        except Reconnect:
            pass
        except Exception as exc:
            if not self._cancelled(epoch):
                stable = connected_at is not None and self._monotonic() - connected_at >= 300
                self._failure(exc, connection, epoch=epoch, stable=stable)
        finally:
            if connection is not None:
                try:
                    with self._lock:
                        joined = self._stats["namespace_connected"]
                    if joined:
                        send_protocol(connection, f"41{NAMESPACE},")
                    connection.close(timeout=1)
                except Exception:
                    pass
            if secured is not None:
                try:
                    secured.close()
                except Exception:
                    pass
            if session is not None:
                try:
                    session.close()
                except Exception:
                    pass
            with self._lock:
                self._connection = None
                self._stats.update(connected=False, namespace_connected=False)

    def _run(self) -> None:
        try:
            while not self._closed.is_set():
                with self._lock:
                    self._prune_locked()
                    ready = (
                        not self._stats["auth_refresh_required"]
                        and self._clock() >= self._retry_until
                    )
                    epoch = self._epoch
                    self._reconnect.clear()
                if ready:
                    self._attempt(epoch)
                self._reconnect.wait(0.5)
        except Exception as exc:
            with self._lock:
                self._stats.update(last_error_type=type(exc).__name__, stage="failed")
        finally:
            with self._lock:
                self._authenticated = False
                self._stats.update(
                    authenticated=False,
                    connected=False,
                    namespace_connected=False,
                    stage="stopped",
                )
