import uuid
import time
import logging
import requests
from . import network, tui
from .network import REQUEST_TIMEOUT, is_retryable
from .number_push import is_valid_number_code

logger = logging.getLogger(__name__)


def submit_number_code(in_session, rollcall_id, number_code, started_at=None):
    print = tui.log_and_print
    answer_url = f"{network.BASE_URL}/api/rollcall/{rollcall_id}/answer_number_rollcall"
    t00 = started_at or time.time()

    payload = {
        "deviceId": str(uuid.uuid4()),
        "numberCode": number_code
    }
    request_headers = network.api_headers(in_session)
    try:
        response = in_session.put(answer_url, json=payload, headers=request_headers, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        if response.status_code == 200:
            print("Number code rollcall answered successfully.")
            tui.update_rollcall(state="success")
            time.sleep(5)
            t01 = time.time()
            print(f"Time: {t01 - t00:.2f} s.")
            return True
        t01 = time.time()
        print(f"Failed to submit number code. Status: {response.status_code}\nTime: {t01 - t00:.2f} s.")
        return False
    except requests.RequestException as e:
        if is_retryable(e):
            raise
        t01 = time.time()
        print(f"Failed to submit number code: {e}\nTime: {t01 - t00:.2f} s.")
        return False


def send_code(in_session, rollcall_id, before_submit=None, number_push=None, course_id=None):
    print = tui.log_and_print
    t00 = time.time()

    if number_push is None:
        t01 = time.time()
        print(f"No number push listener active; unable to get number code.\nTime: {t01 - t00:.2f} s.")
        return False

    if number_push.is_discarded(rollcall_id, course_id):
        t01 = time.time()
        print(f"Number rollcall {rollcall_id} ended or already handled; skipping submission.\nTime: {t01 - t00:.2f} s.")
        return False

    number_code = number_push.get_code(rollcall_id, course_id)
    if not is_valid_number_code(number_code):
        push_status = number_push.status() if hasattr(number_push, "status") else None
        logger.info(
            "No push number code matched: rollcall_id=%s has_course_id=%s push_status=%s",
            rollcall_id,
            course_id is not None,
            push_status if isinstance(push_status, dict) else None,
        )
        t01 = time.time()
        print(f"No valid number code received from push notification yet.\nTime: {t01 - t00:.2f} s.")
        return False

    print("Number code obtained from push notification.")
    print("Number code: ", number_code)

    if before_submit is not None and not before_submit(number_code):
        return False

    if number_push.is_discarded(rollcall_id, course_id):
        t01 = time.time()
        print(f"Number rollcall {rollcall_id} stopped while waiting; skipping submission.\nTime: {t01 - t00:.2f} s.")
        return False
    latest_code = number_push.get_code(rollcall_id, course_id)
    if not is_valid_number_code(latest_code):
        t01 = time.time()
        print(f"Push number code for rollcall {rollcall_id} expired while waiting; skipping submission.\nTime: {t01 - t00:.2f} s.")
        return False
    number_code = latest_code

    submitted = submit_number_code(
        in_session,
        rollcall_id,
        number_code,
        started_at=t00,
    )
    if submitted:
        number_push.discard(rollcall_id, course_id)
    return submitted

