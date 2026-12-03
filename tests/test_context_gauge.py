import json
import re
import subprocess
from datetime import datetime
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DRIVER = REPO / "tests" / "context_gauge_driver.mjs"
CLOCK_RE = r" \| \d{4}-\d{2}-\d{2} \d{2}:\d{2} 周[一二三四五六日]\(UTC[+-]\d+(?:\.\d)?\)\]$"


MINUTE = 60 * 1000
T0 = int(datetime(2026, 12, 3, 15, 0).timestamp() * 1000)
AT_T0 = {"now": datetime(2026, 12, 3, 15, 0).isoformat()}
CLOSING = "⚠ 快到 DDL:停止探索,写交付物并登记"


def drive(scenario: str, payload: dict) -> dict:
    result = subprocess.run(
        ["node", "--experimental-strip-types", str(DRIVER), scenario, json.dumps(payload, ensure_ascii=False)],
        capture_output=True,
        text=True,
        cwd=REPO,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def usage(tokens: int, pct: int, window: int = 200000) -> dict:
    return {"usage": {"tokens": tokens, "window": window, "percent": pct}}


def test_gauge_line_tiers_with_clock() -> None:
    normal = drive("line", {"tokens": 48000, "contextWindow": 200000})["line"]
    assert re.fullmatch(r"\[ctx 24% 48k/200k" + CLOCK_RE, normal)
    warn = drive("line", {"tokens": 66000, "contextWindow": 200000})["line"]
    assert warn.startswith("[ctx 33% 66k/200k")
    assert "水位已高" in warn
    assert re.search(CLOCK_RE, warn)
    urgent = drive("line", {"tokens": 104000, "contextWindow": 200000})["line"]
    assert urgent.startswith("[ctx 52% 104k/200k")
    assert "立刻用 compact 压缩自己" in urgent
    assert re.search(CLOCK_RE, urgent)


def test_first_result_reports_then_throttled() -> None:
    out = drive("attach", {"steps": [
        usage(40000, 20),
        usage(41000, 20),
    ]})
    assert re.fullmatch(r"\[ctx 20% 40k/200k" + CLOCK_RE, out["results"][0]["appended"])
    assert out["results"][1]["appended"] is None


def test_pct_bucket_cross_reports() -> None:
    out = drive("attach", {"steps": [
        usage(40000, 20),
        usage(41000, 20),
        usage(50000, 25),
    ]})
    assert out["results"][0]["appended"] is not None
    assert out["results"][1]["appended"] is None
    assert out["results"][2]["appended"] is not None


def test_high_water_reports_every_tool() -> None:
    out = drive("attach", {"steps": [
        usage(104000, 52),
        usage(106000, 53),
    ]})
    assert out["results"][0]["appended"] is not None
    assert out["results"][1]["appended"] is not None
    assert "立刻用 compact 压缩自己" in out["results"][1]["appended"]


def test_compact_resets_throttle() -> None:
    out = drive("attach", {"steps": [
        usage(49000, 24),
        {"compact": True},
        usage(50000, 25),
    ]})
    assert out["results"][0]["appended"] is not None
    assert re.fullmatch(r"\[ctx 25% 50k/200k" + CLOCK_RE, out["results"][1]["appended"])


def test_error_result_also_reported() -> None:
    out = drive("attach", {"steps": [{"isError": True, **usage(40000, 20)}]})
    assert re.fullmatch(r"\[ctx 20% 40k/200k" + CLOCK_RE, out["results"][0]["appended"])


def test_unknown_usage_no_attach() -> None:
    out = drive("attach", {"steps": [{"usage": None}, usage(40000, 20)]})
    assert out["results"][0]["appended"] is None
    assert re.fullmatch(r"\[ctx 20% 40k/200k" + CLOCK_RE, out["results"][1]["appended"])


def test_structured_content_preserved() -> None:
    out = drive("attach", {"steps": [
        {"structuredContent": {"rows": 3}, **usage(40000, 20)},
        usage(41000, 20),
    ]})
    assert out["results"][0]["structuredContent"] == {"rows": 3}
    assert out["results"][1]["structuredContent"] is None


def test_no_status_line_of_our_own() -> None:
    out = drive("attach", {"steps": [{"hasUI": True, **usage(49000, 24.5)}, {"hasUI": True, **usage(104000, 52)}, {"turnEnd": True}, {"hasUI": True, **usage(41000, 21)}]})
    assert out["statuses"] == []


def clock_of(ms: int | None) -> str:
    return "" if ms is None else datetime.fromtimestamp(ms / 1000).strftime("%Y-%m-%d %H:%M")


def test_ddl_forms_taken_and_refused() -> None:
    forms = ["+40m", "40m", "1.5h", "15:30", "2026-12-03 16:00", "2026-12-04T09:05:30"]
    taken = {form: clock_of(drive("parse", {"text": form, **AT_T0})["deadline"]) for form in forms}
    assert taken == {
        "+40m": "2026-12-03 15:40",
        "40m": "2026-12-03 15:40",
        "1.5h": "2026-12-03 16:30",
        "15:30": "2026-12-03 15:30",
        "2026-12-03 16:00": "2026-12-03 16:00",
        "2026-12-04T09:05:30": "2026-12-04 09:05",
    }
    refused = ["14:00", "15:00", "0m", "-10m", "tomorrow", "2026-13-01T10:00", "2026-12-03T24:00", "25:61", "", None]
    assert [drive("parse", {"text": form, **AT_T0})["deadline"] for form in refused] == [None] * len(refused)


def test_ddl_line_counts_minutes_and_warns_near_the_end() -> None:
    start, deadline = T0, T0 + 40 * MINUTE
    line = lambda minutes: drive("ddlLine", {"start": start, "deadline": deadline, "now": int(T0 + minutes * MINUTE)})["line"]
    assert line(0) == "已过 0 分 / 剩 40 分"
    assert line(12.5) == "已过 12 分 / 剩 27 分"
    assert line(35) == "已过 35 分 / 剩 5 分"
    assert line(36) == "已过 36 分 / 剩 4 分 " + CLOSING
    assert line(40 - 1 / MINUTE) == "已过 39 分 / 剩 0 分 " + CLOSING
    assert line(41.5) == "已过 41 分 / DDL 已过 1 分 ⚠ 已过 DDL:停止探索,写交付物并登记"
    closing = {span: drive("closingAt", {"start": T0, "deadline": T0 + span * MINUTE})["at"] for span in [15, 40, 60, 480]}
    assert {span: (T0 + span * MINUTE - at) // MINUTE for span, at in closing.items()} == {15: 2, 40: 4, 60: 6, 480: 10}


def test_gauge_line_with_ddl() -> None:
    out = drive("line", {"tokens": 48000, "contextWindow": 200000, "now": T0 + 3 * MINUTE, "ddl": {"start": T0, "deadline": T0 + 40 * MINUTE}})["line"]
    assert out == "[ctx 24% 48k/200k | 已过 3 分 / 剩 37 分]"
    dark = drive("line", {"tokens": None, "contextWindow": 200000, "now": T0 + 3 * MINUTE, "ddl": {"start": T0, "deadline": T0 + 40 * MINUTE}})["line"]
    assert dark == "[ddl 已过 3 分 / 剩 37 分]"


def test_ddl_set_reports_every_five_minutes_and_through_the_closing_window() -> None:
    at = lambda minutes: {**usage(41000, 20), "now": int(T0 + minutes * MINUTE)}
    out = drive("attach", {"steps": [
        at(0),
        {"set": "+40m", "now": T0 + MINUTE},
        at(3),
        at(5),
        at(8),
        at(8.02),
        at(38),
        at(38.5),
        {"set": None, "now": T0 + 39 * MINUTE},
        at(40),
    ]})
    assert out["sets"] == ["DDL 已设:已过 0 分 / 剩 40 分。之后每 5 分钟报一次,快到点时提醒收尾。", "DDL 已取消,报时恢复为时钟。"]
    lines = [step["appended"] for step in out["results"]]
    assert re.fullmatch(r"\[ctx 21% 41k/200k" + CLOCK_RE, lines[0])
    assert re.fullmatch(r"\[ctx 21% 41k/200k" + CLOCK_RE, lines[7])
    assert [None if line is None else line.split(" | ")[1] for line in lines] == [
        lines[0].split(" | ")[1],
        "已过 2 分 / 剩 38 分]",
        None,
        "已过 7 分 / 剩 33 分]",
        None,
        "已过 37 分 / 剩 3 分 " + CLOSING + "]",
        "已过 37 分 / 剩 2 分 " + CLOSING + "]",
        lines[7].split(" | ")[1],
    ]


def test_ddl_refused_keeps_the_clock() -> None:
    out = drive("attach", {"steps": [
        {"set": "14:00", "now": T0},
        usage(41000, 20),
        {"set": None, "now": T0},
    ]})
    assert out["sets"][0].startswith("认不出或已经过去的期限「14:00」")
    assert out["sets"][1] == "没有设过 DDL。"
    assert re.fullmatch(r"\[ctx 21% 41k/200k" + CLOCK_RE, out["results"][0]["appended"])


def test_clock_reports_every_five_minutes() -> None:
    at = lambda minutes: {**usage(41000, 21), "now": int(T0 + minutes * MINUTE)}
    out = drive("attach", {"steps": [at(0), at(4), at(5), at(9), at(10)]})
    assert [step["appended"] is not None for step in out["results"]] == [True, False, True, False, True]


def test_ddl_time_is_reported_while_the_water_is_unknown() -> None:
    at = lambda minutes: {**usage(41000, 20), "now": int(T0 + minutes * MINUTE)}
    dark = lambda minutes: {"usage": None, "now": int(T0 + minutes * MINUTE)}
    out = drive("attach", {"steps": [
        {"set": "+40m", "now": T0},
        dark(1),
        dark(3),
        dark(6),
        at(7),
        dark(38),
        dark(38.5),
    ]})
    assert [step["appended"] for step in out["results"]] == [
        "[ddl 已过 1 分 / 剩 39 分]",
        None,
        "[ddl 已过 6 分 / 剩 34 分]",
        "[ctx 21% 41k/200k | 已过 7 分 / 剩 33 分]",
        "[ddl 已过 38 分 / 剩 2 分 ⚠ 快到 DDL:停止探索,写交付物并登记]",
        "[ddl 已过 38 分 / 剩 1 分 ⚠ 快到 DDL:停止探索,写交付物并登记]",
    ]
