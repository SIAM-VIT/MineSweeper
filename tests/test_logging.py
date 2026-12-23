import json
import logging

import pytest

from app.core.logging_setup import JsonFormatter, configure_logging


def _format(message: str, **extra: object) -> dict[str, object]:
    record = logging.LogRecord("test", logging.INFO, __file__, 1, message, None, None)
    for key, value in extra.items():
        setattr(record, key, value)
    return json.loads(JsonFormatter().format(record))


def test_output_is_one_json_object() -> None:
    data = _format("hello")
    assert data["message"] == "hello"
    assert data["level"] == "INFO"


def test_context_fields_are_included_when_given() -> None:
    data = _format("match event", match_id="m-1", user_id="u-7")
    assert data["match_id"] == "m-1"
    assert data["user_id"] == "u-7"


def test_context_fields_are_omitted_when_absent() -> None:
    data = _format("plain")
    assert "match_id" not in data
    assert "user_id" not in data


def test_configure_logging_sets_level(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("WARNING")
    logging.getLogger("x").info("should be hidden")
    logging.getLogger("x").warning("should appear")
    out = capsys.readouterr().out.strip().splitlines()
    assert len(out) == 1
    assert json.loads(out[0])["message"] == "should appear"
