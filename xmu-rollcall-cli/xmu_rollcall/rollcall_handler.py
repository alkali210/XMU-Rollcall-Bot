import time
import logging
from . import network, tui
from .network import is_retryable
from decimal import Decimal, ROUND_CEILING
from .verify import send_code
from .config import get_rollcall_settings, normalize_rollcall_settings
from .radar import answer_radar

logger = logging.getLogger(__name__)
WAIT_POLL_INTERVAL = 5
WAIT_TIMEOUT = 300
SIGNED_ROLLCALL_STATUS = "on_call_fine"


def _extract_student_rollcalls(payload):
    if isinstance(payload, dict):
        students = payload.get("student_rollcalls")
        if isinstance(students, list):
            return students
        nested_data = payload.get("data")
        if isinstance(nested_data, dict):
            return _extract_student_rollcalls(nested_data)
    return []

def _is_signed_student(student):
    """Return True when Tronclass marks this student as already signed.

    The student_rollcalls API returns every classmate with explicit state
    fields.  In observed payloads, signed rows look like:
    ``{"rollcall_status": "on_call_fine", "status": "on_call"}``, while
    students who have not signed yet during an active rollcall do not need to
    be inferred from any negative status.  Therefore the wait strategy counts
    only the positive ``rollcall_status == "on_call_fine"`` signal and must not
    infer signed state from ``updated_at`` or from ``status``.
    """
    if not isinstance(student, dict):
        return False
    rollcall_status = str(student.get("rollcall_status") or "").lower()
    return rollcall_status == SIGNED_ROLLCALL_STATUS

def _count_signed_students(students):
    """Count classmates who have already signed according to API statuses."""
    valid_students = [student for student in students if isinstance(student, dict)]
    count = sum(1 for student in valid_students if _is_signed_student(student))
    logger.debug(
        "Signed count by API status: count=%s total=%s",
        count,
        len(valid_students),
    )
    return count

def _fetch_attendance(session, rollcall_id):
    """Return signed and total students, or None for unavailable data."""
    try:
        resp = session.get(
            f"{network.BASE_URL}/api/rollcall/{rollcall_id}/student_rollcalls",
            timeout=10,
        )
        resp.raise_for_status()
        if resp.status_code == 200:
            students = _extract_student_rollcalls(resp.json())
            if not students or any(not isinstance(student, dict) for student in students):
                logger.debug("Attendance list empty or malformed for rollcall_id=%s", rollcall_id)
                return None
            return _count_signed_students(students), len(students)
        logger.debug("Attendance query returned HTTP %s for rollcall_id=%s", resp.status_code, rollcall_id)
    except Exception as exc:
        if is_retryable(exc):
            raise
        logger.debug("Failed to fetch signed count for rollcall_id=%s: %s", rollcall_id, exc)
    return None


def _choose_wait_target(settings):
    wait_value = settings.get("wait_before_answer", False)
    if wait_value is False:
        return 0
    try:
        wait_count = int(wait_value)
    except (TypeError, ValueError):
        return 0
    return wait_count if wait_count > 0 else 0

def _wait_status_line(count_text, target, number_code=None):
    code_text = f" | Number code: {number_code}" if number_code else ""
    return f"\r  Signed: {count_text}/{target}{code_text}"

def wait_for_classmates(session, rollcall_id, settings, number_code=None):
    """Return whether submission may proceed within one five-minute wait round."""
    print = tui.log_and_print
    settings = normalize_rollcall_settings(settings)
    wait_value = settings["wait_before_answer"]
    percentage = (Decimal(wait_value[:-1])
                  if isinstance(wait_value, str) and wait_value.endswith("%") else None)
    target = _choose_wait_target(settings)
    if percentage is None and target <= 0:
        return True

    deadline = time.monotonic() + WAIT_TIMEOUT

    def timed_out():
        if time.monotonic() >= deadline:
            print(f"\nRollcall {rollcall_id}: five-minute wait ended; returning to monitor without submitting.")
            return True
        return False

    target_label = f"{percentage}% of students" if percentage is not None else f"{target} classmate(s)"
    tui.update_rollcall(state="waiting", target_label=target_label, number_code=number_code)
    print(f"Waiting for {target_label} to answer before signing... Ctrl+P to skip waiting.")
    if number_code:
        print(f"Number code: {number_code}")
    with tui.submission_shortcut() as wait:
        while True:
            if timed_out():
                return False
            attendance = _fetch_attendance(session, rollcall_id)
            if wait(0):
                print("\nCtrl+P to skip waiting")
                return True
            if timed_out():
                return False
            count = attendance[0] if attendance is not None else None
            if count is not None:
                if percentage is not None:
                    total = attendance[1]
                    target = int((percentage * total / 100).to_integral_value(rounding=ROUND_CEILING))
                    display_target = f"{total} | Target: {percentage}% ({target} students)"
                else:
                    display_target = target
                tui.update_rollcall(signed=count, total=attendance[1], target=target,
                                    target_label=f"{target_label} ({target} students)" if percentage is not None else target_label)
                print(_wait_status_line(count, display_target, number_code), end="", flush=True)
                if count >= target:
                    print()
                    return True
            else:
                tui.update_rollcall(signed=None, total=None)
                code_text = f" | Number code: {number_code}" if number_code else ""
                print(f"\r  Signed: unknown | Target: {target_label}, retrying...{code_text}", end="", flush=True)

            sleep_seconds = min(WAIT_POLL_INTERVAL, max(0, deadline - time.monotonic()))
            if wait(sleep_seconds):
                print("\nCtrl+P to skip waiting")
                return True

def process_rollcalls(data, session, account=None, number_push=None):
    """处理签到数据"""
    result = handle_rollcalls(data, session, account, number_push=number_push)
    return {'rollcalls': []} if False in result else data

def extract_rollcalls(data):
    """提取签到信息"""
    rollcalls = data['rollcalls']
    result = []
    if rollcalls:
        rollcall_count = len(rollcalls)
        for rollcall in rollcalls:
            result.append({
                'course_id': rollcall.get('course_id'),
                'course_title': rollcall['course_title'],
                'created_by_name': rollcall['created_by_name'],
                'department_name': rollcall['department_name'],
                'is_expired': rollcall['is_expired'],
                'is_number': rollcall['is_number'],
                'is_radar': rollcall['is_radar'],
                'rollcall_id': rollcall['rollcall_id'],
                'rollcall_status': rollcall['rollcall_status'],
                'scored': rollcall['scored'],
                'status': rollcall['status']
            })
    else:
        rollcall_count = 0
    return rollcall_count, result

def handle_rollcalls(data, session, account=None, number_push=None):
    """处理签到流程"""
    print = tui.log_and_print
    count, rollcalls = extract_rollcalls(data)
    answer_status = [False for _ in range(count)]
    settings = get_rollcall_settings(account or {})

    if count:
        print(time.strftime("%H:%M:%S", time.localtime()), f"New rollcall(s) found!\n")
        for i in range(count):
            tui.update_rollcall(rollcall=rollcalls[i], index=i + 1, count=count)
            print(f"{i+1} of {count}:")
            print(f"Course name: {rollcalls[i]['course_title']}, rollcall created by {rollcalls[i]['department_name']} {rollcalls[i]['created_by_name']}.")

            if rollcalls[i]['is_radar']:
                logger.info("Radar rollcall detected: rollcall_id=%s", rollcalls[i]['rollcall_id'])
                temp_str = "Radar rollcall"
            elif rollcalls[i]['is_number']:
                temp_str = "Number rollcall"
            else:
                temp_str = "QRcode rollcall"
            print(f"Rollcall type: {temp_str}\n")

            if (rollcalls[i]['status'] == 'absent') & (rollcalls[i]['is_number']) & (not rollcalls[i]['is_radar']):
                wait_timed_out = False

                def before_submit(_number_code, rollcall_id=rollcalls[i]['rollcall_id']):
                    nonlocal wait_timed_out
                    tui.update_rollcall(number_code=_number_code)
                    wait_timed_out = not wait_for_classmates(
                        session, rollcall_id, settings, number_code=_number_code
                    )
                    if wait_timed_out:
                        return False
                    tui.update_rollcall(state="submitting")
                    return True

                send_kwargs = {"before_submit": before_submit}
                if number_push is not None:
                    send_kwargs["number_push"] = number_push
                    send_kwargs["course_id"] = rollcalls[i].get('course_id')
                if send_code(session, rollcalls[i]['rollcall_id'], **send_kwargs):
                    answer_status[i] = True
                elif not wait_timed_out:
                    print("Answering failed.")
                tui.update_rollcall(state="timeout" if wait_timed_out else
                                    "success" if answer_status[i] else "failed")
            elif rollcalls[i]['status'] == 'absent' and rollcalls[i]['is_radar'] and not rollcalls[i]['is_expired']:
                if wait_for_classmates(session, rollcalls[i]['rollcall_id'], settings):
                    answer_status[i] = answer_radar(session, rollcalls[i]['rollcall_id'])
                    tui.update_rollcall(state="success" if answer_status[i] else "failed")
                else:
                    tui.update_rollcall(state="timeout")
            elif rollcalls[i]['status'] == 'on_call_fine':
                print("Already answered.")
                if number_push is not None:
                    number_push.discard(rollcalls[i]['rollcall_id'], rollcalls[i].get('course_id'))
                answer_status[i] = True
                tui.update_rollcall(state="already")
            else:
                print(f"Answering failed. {temp_str} not supported yet.")
                print("Waiting for 5 minutes before next attempt...")
                tui.update_rollcall(state="unsupported")
                time.sleep(300)

    return answer_status
