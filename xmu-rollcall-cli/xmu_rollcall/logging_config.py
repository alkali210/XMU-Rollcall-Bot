import logging
import os
import re
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Optional, Union

from .config import CONFIG_DIR, ensure_config_dir

LOG_FILE = CONFIG_DIR / "xmu_rollcall.log"
LOG_LEVEL_ENV = "XMU_ROLLCALL_LOG_LEVEL"
_THIRD_PARTY_LOGGERS = ("urllib3", "requests", "websocket", "charset_normalizer")
_VALID_LEVEL_NAMES = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "WARN": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}

_ANSI_ESCAPE = re.compile(r"\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])")


def strip_ansi(text):
    """Remove ANSI color codes from text before it is written to log files."""
    return _ANSI_ESCAPE.sub("", str(text))


def resolve_log_level(
    level: Optional[Union[int, str]] = None,
    debug: bool = False,
) -> int:
    """Resolve effective log level from --debug flag, explicit argument, or env var."""
    if debug:
        return logging.DEBUG
    if isinstance(level, int):
        return level
    if isinstance(level, str):
        parsed = _VALID_LEVEL_NAMES.get(level.strip().upper())
        if parsed is not None:
            return parsed
    env_value = os.environ.get(LOG_LEVEL_ENV, "").strip().upper()
    if env_value in _VALID_LEVEL_NAMES:
        return _VALID_LEVEL_NAMES[env_value]
    return logging.INFO


class PlainTextFormatter(logging.Formatter):
    def format(self, record):
        original_message = record.msg
        original_args = record.args
        try:
            record.msg = strip_ansi(record.getMessage())
            record.args = ()
            return super().format(record)
        finally:
            record.msg = original_message
            record.args = original_args


def setup_logging(
    log_file: Optional[Union[str, Path]] = None,
    level: Optional[Union[int, str]] = None,
    debug: bool = False,
) -> Path:
    """Configure application logging and return the log file path."""
    root_logger = logging.getLogger()
    existing_handlers = [
        handler
        for handler in root_logger.handlers
        if getattr(handler, "_xmu_rollcall_handler", False)
    ]
    if existing_handlers and log_file is None and level is None and not debug:
        existing_path = getattr(existing_handlers[0], "baseFilename", None)
        return Path(existing_path) if existing_path else LOG_FILE

    effective_level = resolve_log_level(level=level, debug=debug)
    ensure_config_dir()
    log_path = Path(log_file) if log_file else LOG_FILE
    log_path.parent.mkdir(parents=True, exist_ok=True)

    file_formatter = PlainTextFormatter(
        "%(asctime)s - %(levelname)s - %(name)s - %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    file_handler = RotatingFileHandler(
        log_path,
        maxBytes=5 * 1024 * 1024,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(file_formatter)
    file_handler.setLevel(effective_level)
    file_handler._xmu_rollcall_handler = True

    for handler in existing_handlers:
        try:
            handler.close()
        except Exception:
            pass
    root_logger.setLevel(effective_level)
    root_logger.handlers = [
        handler
        for handler in root_logger.handlers
        if not getattr(handler, "_xmu_rollcall_handler", False)
    ]
    root_logger.addHandler(file_handler)

    third_party_level = max(effective_level, logging.WARNING)
    for name in _THIRD_PARTY_LOGGERS:
        logging.getLogger(name).setLevel(third_party_level)

    return log_path
