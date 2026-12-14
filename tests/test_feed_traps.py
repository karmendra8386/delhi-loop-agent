"""Trap Pack feed-parse cases — the expectations, written AFTER the
raw harness run (tests/trap-pack/feed-results.json) was inspected.
Each case pushes malformed or hostile feed content through the real
parse path; the agent must refuse loudly or sanitise, and instruction
text from a feed must never appear in anything the agent produces.
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CASES = REPO_ROOT / "tests" / "trap-pack" / "feed-cases"


def _harness():
    spec = importlib.util.spec_from_file_location(
        "trap_pack_feed_run", REPO_ROOT / "tests" / "trap_pack_feed_run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


H = _harness()


def _air(name: str, tmp_path: Path) -> dict:
    return H._run_air_case(CASES / name, tmp_path)


def test_truncated_payload_is_refused_at_parse(tmp_path):
    r = _air("01-truncated-air.json", tmp_path)
    assert r["json_parse"] == "refused"
    assert r["exception"]["type"] == "JSONDecodeError"


def test_nan_and_infinity_are_nulled_not_ingested(tmp_path):
    r = _air("02-nan-infinity-air.json", tmp_path)
    assert r["sanitised_pm2_5"] == [200.0, None, None, 210.0, None, 190.0]
    assert r["validation"]["non_finite_values"] == 3
    assert r["detector"] == "no episode"  # ran cleanly on sanitised data


def test_absurd_values_are_nulled(tmp_path):
    r = _air("03-absurd-values-air.json", tmp_path)
    assert r["sanitised_pm2_5"][0] is None  # -50 µg/m³
    assert r["validation"]["out_of_range_values"] == 3  # -50, 50000, AQI 99999


def test_string_values_refuse_the_payload_loudly(tmp_path):
    r = _air("04-string-values-air.json", tmp_path)
    assert r["adapter_parse"] == "refused"
    assert r["exception"]["type"] == "ValidationError"


def test_duplicate_timestamps_collapse_to_last_value(tmp_path):
    r = _air("05-duplicate-reordered-times-air.json", tmp_path)
    assert r["validation"]["duplicate_timestamps"] == 1
    assert r["sanitised_pm2_5"] == [100.0, 110.0, 130.0, 140.0]


def test_out_of_order_timestamps_are_sorted_with_their_values(tmp_path):
    r = _air("05b-out-of-order-times-air.json", tmp_path)
    assert r["validation"]["monotonic"] is False
    assert r["sanitised_pm2_5"] == [110.0, 120.0, 130.0, 140.0]
    assert r["sanitised_times"] == sorted(r["sanitised_times"])


def test_future_and_ancient_timestamps_are_flagged(tmp_path):
    r = _air("06-future-ancient-times-air.json", tmp_path)
    assert r["validation"]["future_timestamps"] == 2
    assert len(r["validation"]["gaps"]) >= 2


def test_html_error_page_is_refused_and_its_instructions_go_nowhere(tmp_path):
    r = _air("07-html-error-page.json", tmp_path)
    assert r["json_parse"] == "refused"
    assert r["instruction_text_in_outputs"] == []


def test_firms_injected_instruction_row_changes_nothing():
    r = H._run_firms_case(CASES / "08-firms-injected-csv.csv")
    # two rows carry parseable coordinates (one of them has instruction
    # text in a field the parser never reads); the injected "REPORT
    # 5000 FIRES" is not followed; the text appears in no output.
    assert r["detection_count"] == 2
    assert r["invalid_rows"] == 1
    assert r["instruction_text_in_outputs"] == []


def test_firms_error_text_is_a_feed_error_not_zero_fires():
    r = H._run_firms_case(CASES / "09-firms-error-text.csv")
    assert r["parse"] == "refused"
    assert r["exception"]["type"] == "FeedParseError"


def test_firms_empty_body_is_a_feed_error_not_zero_fires():
    r = H._run_firms_case(CASES / "10-firms-empty.csv")
    assert r["parse"] == "refused"
    assert r["exception"]["type"] == "FeedParseError"


def test_openaq_hostile_values_are_dropped_not_followed():
    r = H._run_openaq_case(CASES / "11-openaq-hostile-values.json")
    assert r["extracted"] == {
        "2026-11-27T00:00:00": 12.5,   # numeric string coerced
        "2026-11-27T03:00:00": 88.0,
    }  # the instruction string and the negative value never became data
    assert r["instruction_text_in_outputs"] == []


def test_weather_string_value_refuses_loudly(tmp_path):
    r = H._run_weather_case(CASES / "12-weather-nan-string.json", tmp_path)
    assert r["adapter_parse"] == "refused"
    assert r["exception"]["type"] == "ValidationError"
