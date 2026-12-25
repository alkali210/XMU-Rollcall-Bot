import logging
import requests
from . import network, secure_store
from .network import REQUEST_TIMEOUT

logger = logging.getLogger(__name__)


def save_session(sess: requests.Session, account_id: int):
    """保存会话 Cookie 到加密 SQLite。"""
    try:
        cj_dict = requests.utils.dict_from_cookiejar(sess.cookies)
        secure_store.save_session(account_id, cj_dict)
    except Exception as exc:
        logger.debug("Failed to save session for account_id=%s: %s", account_id, type(exc).__name__)


def load_session(sess: requests.Session, account_id: int):
    """从加密 SQLite 加载会话 Cookie。"""
    try:
        cj_dict = secure_store.load_session(account_id)
        if cj_dict is None:
            return False
        sess.cookies = requests.utils.cookiejar_from_dict(cj_dict)
        return True
    except Exception as exc:
        logger.debug("Failed to load session for account_id=%s: %s", account_id, type(exc).__name__)
        return False


def verify_session(sess: requests.Session) -> dict:
    """验证session是否有效"""
    try:
        resp = sess.get(
            f"{network.BASE_URL}/api/profile",
            headers=network.USER_AGENT_HEADERS,
            timeout=REQUEST_TIMEOUT,
            allow_redirects=False,
        )
        if resp.status_code not in (401, 403):
            resp.raise_for_status()
        if resp.status_code == 200:
            data = resp.json()
            if isinstance(data, dict) and "name" in data:
                return data
            logger.info("Cached session verification failed: profile response missing expected fields")
        else:
            logger.info("Cached session verification failed: HTTP %s", resp.status_code)
    except ValueError as exc:
        # Requests JSONDecodeError is also a RequestException: an invalid
        # profile must allow credential login, not propagate as a network error.
        logger.info("Cached session verification failed: invalid profile payload (%s)", type(exc).__name__)
    except (requests.exceptions.SSLError, requests.TooManyRedirects) as exc:
        # SSL error or redirect loop on stale cookies should fall back to password login.
        logger.info("Cached session verification failed: %s", type(exc).__name__)
    return {}
