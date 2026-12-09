import json
import subprocess
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
DRIVER = REPO / "tests" / "task_prune_driver.mjs"


def drive(scenario: str, payload: dict | None = None) -> dict:
    raw = json.dumps(payload or {}, ensure_ascii=False)
    via_stdin = len(raw) > 60_000
    result = subprocess.run(
        ["node", "--experimental-strip-types", str(DRIVER), scenario, "-" if via_stdin else raw],
        input=raw if via_stdin else None,
        capture_output=True,
        text=True,
        cwd=REPO,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def user(text: str = "开工") -> dict:
    return {"user": text}


def call(cid: str, name: str, args: dict | None = None, result="", ops: list | None = None, missing: bool = False) -> dict:
    return {"id": cid, "name": name, "args": args or {}, "result": result, "ops": ops or [], "missing": missing}


def added(cid: str, n: int, text: str, kind: str | None = None) -> dict:
    args: dict = {"action": "add", "text": text}
    op: dict = {"op": "add", "id": n, "text": text}
    if kind:
        args["type"] = kind
        op["type"] = kind
    return call(cid, "todo", args, f"已加 #{n}", [op])


def marked(cid: str, n: int, status: str, completion: str | None = None) -> dict:
    op: dict = {"op": "status", "id": n, "status": status, "callId": cid}
    args: dict = {"action": "status", "id": n, "status": status}
    if status == "done":
        op["doneAt"] = 1
    if completion:
        op["completion"] = completion
        args["completion"] = completion
    return call(cid, "todo", args, f"#{n} → {status}", [op])


def heavy(cid: str, fill: int = 160000, name: str = "bash", args: dict | None = None) -> dict:
    return call(cid, name, args or {"command": "cat big.txt"}, {"fill": fill})


def turn(tid: str, *calls: dict, text: str | None = None) -> dict:
    step: dict = {"id": tid, "calls": list(calls)}
    if text:
        step["text"] = text
    return step


def list_two() -> list[dict]:
    return [user(), turn("a1", added("c_add1", 1, "摸清调用链", "explore"), added("c_add2", 2, "改汇率", "write"))]


def work(n: int, cid: str, fill: int = 160000) -> list[dict]:
    return [turn(f"a{cid}in", marked(f"c_in_{cid}", n, "in_progress")), turn(f"a{cid}big", heavy(f"c_big_{cid}", fill))]


def task(n: int, cid: str, fill: int = 160000, completion: str | None = "结论") -> list[dict]:
    return [*work(n, cid, fill), turn(f"a{cid}done", marked(f"c_done_{cid}", n, "done", completion))]


def session(steps: list[dict], **payload) -> dict:
    return drive("session", {"steps": steps, **payload})


def verdicts(out: dict, kind: str) -> list[dict]:
    return [item for turn_result in out["turns"] for item in turn_result["verdicts"] or [] if item["verdict"] == kind]


def view_ids(out: dict) -> list[str]:
    return [item["id"] for item in out["view"]]


def retentions(out: dict) -> list[dict]:
    return [item for item in out["view"] if item["role"] == "custom_message"]


def test_next_task_start_prunes_finished_task_and_keeps_rest() -> None:
    out = session([*list_two(), *task(1, "1"), turn("a4b", marked("c_in_2", 2, "in_progress")), turn("a5", heavy("c_read", 8000, "read")), turn("a6", marked("c_done_2", 2, "done", "三处都换了"))])
    assert [item["id"] for item in verdicts(out, "pruned")] == [1]
    assert "a1big" not in view_ids(out) and "a1in" not in view_ids(out) and "a1done" not in view_ids(out)
    assert "a1" in view_ids(out) and "a5" in view_ids(out) and "a6" in view_ids(out)
    assert out["orphans"] == 0
    assert len(retentions(out)) == 1 and "摸清调用链" in retentions(out)[0]["text"] and "结论" in retentions(out)[0]["text"]
    assert out["turns"][-1]["drafts"] == []


def test_anchor_is_the_in_progress_message_not_the_creation() -> None:
    out = drive("evaluate", {"steps": [*list_two(), *task(1, "1"), turn("a4b", marked("c_in_2", 2, "in_progress"))]})
    assert [task_record["startId"] for task_record in out["record"]["tasks"]] == ["a1in"]
    assert "a1" not in out["record"]["omitted"] and "a1in" in out["record"]["omitted"]


def test_productive_assistant_is_kept_and_its_other_results_replaced() -> None:
    steps = [
        user(),
        turn("a1", added("c_add1", 1, "写文件", "write"), added("c_add2", 2, "下一个", "explore")),
        turn("a2", marked("c_in1", 1, "in_progress")),
        turn("a3", call("c_w", "write", {"path": "src/a.ts", "content": "a\nb\nc\n"}, "ok")),
        turn("a4", call("c_e", "edit", {"path": "src/a.ts", "oldText": "a\nb\nc\n", "newText": "a\nb\nc\nd\n"}, "ok"), heavy("c_read", 160000, "read")),
        turn("a5", marked("c_done1", 1, "done", "写完了"), marked("c_in2", 2, "in_progress")),
    ]
    out = session(steps)
    assert [item["id"] for item in verdicts(out, "pruned")] == [1]
    assert [item["calls"] for item in out["view"] if item["id"] == "a4"] == [["c_e", "c_read"]]
    assert [(item["call"], item["placeholder"]) for item in out["view"] if item["role"] == "toolResult" and item["call"] in ("c_e", "c_read", "c_w")] == [("c_w", False), ("c_e", False), ("c_read", True)]
    assert out["orphans"] == 0
    changes = drive("evaluate", {"steps": steps})["record"]["tasks"][0]["changes"]
    assert changes == [{"path": "src/a.ts", "plus": 7, "minus": 3, "version": 2}]


def test_bash_write_signatures_decide_productive() -> None:
    def steps(command: str) -> list[dict]:
        return [user(), turn("a1", added("c_add1", 1, "x", "write")), turn("a2", marked("c_in1", 1, "in_progress")), turn("a3", heavy("c_big")), turn("a3b", heavy("c_cmd", 1000, args={"command": command})), turn("a4", marked("c_done1", 1, "done", "c")), turn("a5", added("c_add2", 2, "y"))]

    for command in ("cat > out.txt <<'EOF'\nhello\nEOF", "python3 -c 'open(\"f\",\"w\").write(\"x\")'", "echo hi > out.txt", "ls 2>/dev/null | grep x >> log.txt", "sed -i 's/a/b/' f.ts"):
        assert "a3b" not in drive("evaluate", {"steps": steps(command)})["record"]["omitted"], command
    for command in ("cat big.txt", "ls 2>/dev/null", "echo 'a->b'", "ps aux | grep node", "echo done 2>&1"):
        assert "a3b" in drive("evaluate", {"steps": steps(command)})["record"]["omitted"], command


def test_user_interjection_inside_interval_is_never_edited() -> None:
    out = session([user(), turn("a1", added("c_add1", 1, "x")), turn("a2", marked("c_in1", 1, "in_progress")), turn("a3", heavy("c_big")), user("顺便看看测试"), turn("a4", heavy("c_big2")), turn("a5", marked("c_done1", 1, "done", "c")), turn("a6", added("c_add2", 2, "y"))])
    assert [item["id"] for item in verdicts(out, "pruned")] == [1]
    assert [item["text"] for item in out["view"] if item["role"] == "user"][-1] == "顺便看看测试"
    assert out["orphans"] == 0


def test_done_without_in_progress_has_no_footprint() -> None:
    out = drive("fold", {"steps": [user(), turn("a1", added("c_add1", 1, "x")), turn("a2", marked("c_done1", 1, "done", "c")), turn("a3", added("c_add2", 2, "y"))]})
    assert out["ledger"]["candidates"] == []


def test_reopen_revokes_candidate_and_keeps_earliest_anchor() -> None:
    steps = [user(), turn("a1", added("c_add1", 1, "x")), turn("a2", marked("c_in1", 1, "in_progress")), turn("a3", heavy("c_big")), turn("a4", marked("c_done1", 1, "done", "c")), turn("a5", marked("c_reopen", 1, "in_progress")), turn("a6", heavy("c_big2", 20000)), turn("a7", marked("c_done2", 1, "done", "c2")), turn("a8", added("c_add2", 2, "y"))]
    assert drive("fold", {"steps": steps[:5]})["ledger"]["candidates"] != []
    assert drive("fold", {"steps": steps[:6]})["ledger"]["candidates"] == []
    record = drive("evaluate", {"steps": steps})["record"]
    assert (record["tasks"][0]["anchorCallId"], record["tasks"][0]["startId"]) == ("c_in1", "a2")


def test_same_message_done_and_start_prunes_immediately() -> None:
    out = session([*list_two(), *work(1, "1"), turn("a4b", marked("c_done_1", 1, "done", "结论"), marked("c_in_2", 2, "in_progress")), turn("a5", heavy("c_work", 5000, "read"))])
    assert [item["id"] for item in verdicts(out, "pruned")] == [1]
    assert "a4b" not in view_ids(out) and "a5" in view_ids(out) and out["orphans"] == 0
    out = session([*list_two(), *work(1, "1"), turn("a4b", marked("c_done_1", 1, "done", "结论"), heavy("c_next", 4000, "read")), turn("a5", added("c_add3", 3, "y"))])
    assert [item["id"] for item in verdicts(out, "pruned")] == [1]
    assert "a4b" in view_ids(out)
    assert [item for item in out["view"] if item["role"] == "toolResult" and item["call"] == "c_done_1"][0]["placeholder"] is True
    assert out["orphans"] == 0


def test_candidate_whose_anchor_was_already_pruned_is_not_held_by_threshold() -> None:
    out = session([*list_two(), *work(1, "1"), turn("a4b", marked("c_done_1", 1, "done", "结论"), marked("c_in_2", 2, "in_progress")), turn("a5", heavy("c_small", 2000, "read")), turn("a6", marked("c_done_2", 2, "done", "小任务完成")), turn("a7", added("c_add3", 3, "z"))])
    assert "a4b" not in view_ids(out)
    assert [item["id"] for item in verdicts(out, "pruned")] == [1, 2]
    assert "a5" not in view_ids(out) and "a6" not in view_ids(out) and out["orphans"] == 0
    assert len(retentions(out)) == 1 and "小任务完成" in retentions(out)[0]["text"]


def test_adjacent_small_tasks_chain_over_threshold() -> None:
    def pair(fill: int) -> list[dict]:
        return [*list_two(), *task(1, "1", fill, "结论一"), *task(2, "2", fill, "结论二"), turn("a9", added("c_add3", 3, "z"))]

    small = session(pair(40000))
    assert small["turns"][-1]["drafts"] == ["custom"] and small["turns"][-1]["verdicts"][0]["reason"].endswith("不足 30000")
    assert len(verdicts(small, "deferred")) == 3 and all(item["reason"].endswith("不足 30000") for item in verdicts(small, "deferred"))
    big = session(pair(80000))
    assert [item["id"] for item in verdicts(big, "pruned")] == [1, 2]
    assert len(retentions(big)) == 1 and "结论一" in retentions(big)[0]["text"] and "结论二" in retentions(big)[0]["text"]
    assert "a1big" not in view_ids(big) and "a2big" not in view_ids(big)


def test_two_tasks_split_by_a_user_message_chain_into_one_retention() -> None:
    out = session([*list_two(), *task(1, "1", 80000, "结论一"), user("顺便看看测试"), *task(2, "2", 80000, "结论二"), turn("a9", added("c_add3", 3, "z"))])
    assert [item["id"] for item in verdicts(out, "pruned")] == [1, 2]
    assert len(retentions(out)) == 1 and "结论一" in retentions(out)[0]["text"] and "结论二" in retentions(out)[0]["text"]
    assert "a1big" not in view_ids(out) and "a2big" not in view_ids(out) and out["orphans"] == 0
    assert [item["text"] for item in out["view"] if item["role"] == "user"][-1] == "顺便看看测试"


def test_unfinished_footprint_inside_interval_defers_until_it_completes() -> None:
    steps = [
        *list_two(),
        turn("a2", marked("c_in1", 1, "in_progress")),
        turn("a3", heavy("c_b1")),
        turn("a4", marked("c_in2", 2, "in_progress")),
        turn("a5", heavy("c_b2")),
        turn("a6", marked("c_in1b", 1, "in_progress")),
        turn("a7", heavy("c_b3")),
        turn("a8", marked("c_done1", 1, "done", "c1")),
        turn("a9", added("c_add3", 3, "z")),
        turn("a10", marked("c_in2b", 2, "in_progress")),
        turn("a11", marked("c_done2", 2, "done", "c2")),
        turn("a12", added("c_add4", 4, "w")),
    ]
    out = session(steps)
    assert {item["reason"] for item in verdicts(out, "deferred")} == {"区间含未完成任务 #2 的足迹"} and len(verdicts(out, "deferred")) == 2
    assert [item["id"] for item in verdicts(out, "pruned")] == [1, 2]
    assert not {"a3", "a5", "a7"} & set(view_ids(out))


def test_compaction_clamps_start_to_the_kept_tail() -> None:
    head = [user(), turn("a1", added("c_add1", 1, "x")), turn("a2", marked("c_in1", 1, "in_progress")), turn("a3", heavy("c_b1"))]
    tail = [turn("a4", heavy("c_b2")), turn("a5", marked("c_done1", 1, "done", "c")), turn("a6", added("c_add2", 2, "y"))]
    at_anchor = drive("evaluate", {"steps": [*head, {"compaction": True, "firstKept": "a2"}, *tail]})["record"]
    assert at_anchor["tasks"][0]["startId"] == "a2" and at_anchor["omitted"] == ["a2", "e5", "a3", "e6", "a4", "e8", "a5", "e10"] and at_anchor["replaced"] == []
    past_anchor = drive("evaluate", {"steps": [*head, {"compaction": True}, *tail]})["record"]
    assert past_anchor["tasks"][0]["startId"] == "a3" and past_anchor["omitted"] == ["a3", "e6", "a4", "e8", "a5", "e10"] and past_anchor["replaced"] == []


def test_compaction_without_a_kept_tail_starts_right_after_the_cut() -> None:
    gone = [user(), turn("a1", added("c_add1", 1, "x")), turn("a2", marked("c_in1", 1, "in_progress")), turn("a3", heavy("c_b1")), turn("a4", marked("c_done1", 1, "done", "c"))]
    for cut in ({"id": "cut", "compaction": True, "firstKept": "cut"}, {"id": "cut", "compaction": True, "firstKept": "nowhere"}, {"raw": {"id": "cut", "type": "compaction", "summary": "摘要"}}):
        out = drive("fold", {"steps": [*gone, cut, turn("a5", added("c_add2", 2, "y"))]})
        assert out["ledger"]["horizonId"] == "a5" and [item["verdict"] for item in drive("evaluate", {"steps": [*gone, cut, turn("a5", added("c_add2", 2, "y"))]})["verdicts"]] == ["invalid"], cut


def test_evaluation_never_reads_entries_before_the_kept_tail() -> None:
    steps = [user(), turn("a1", added("c_add1", 1, "x")), turn("a2", marked("c_in1", 1, "in_progress")), turn("a3", heavy("c_b1")), {"compaction": True}, turn("a4", heavy("c_b2")), turn("a5", marked("c_done1", 1, "done", "c")), turn("a6", added("c_add2", 2, "y"))]
    out = drive("cold", {"steps": steps})
    assert (out["hits"], out["tailReads"] > 0, out["horizonId"]) == (0, True, "a3")
    assert [(item["verdict"], item.get("reason")) for item in out["verdicts"]] == [("pruned", None)]
    assert out["record"]["tasks"][0]["startId"] == "a3" and "a3" in out["record"]["omitted"] and out["record"]["replaced"] == []


def test_task_finished_inside_the_kept_tail_is_pruned_not_discarded() -> None:
    gone = [user(), turn("a1", added("c_add1", 1, "x")), turn("a2", marked("c_in1", 1, "in_progress")), turn("a3", heavy("c_b1")), turn("a4", marked("c_done1", 1, "done", "结论"))]
    kept = drive("cold", {"steps": [*gone, {"id": "cut", "compaction": True, "firstKept": "a3"}, turn("a5", added("c_add2", 2, "y"))]})
    assert [(item["verdict"], item.get("reason")) for item in kept["verdicts"]] == [("pruned", None)]
    assert kept["record"]["tasks"][0]["startId"] == "a3" and kept["record"]["omitted"] == ["a3", "e6", "a4", "e8"] and kept["horizonId"] == "a3"
    assert (kept["hits"], kept["tailReads"] > 0) == (0, True)
    summarized = drive("cold", {"steps": [*gone, {"id": "cut", "compaction": True, "firstKept": "cut"}, turn("a5", added("c_add2", 2, "y"))]})
    assert [(item["verdict"], item.get("reason")) for item in summarized["verdicts"]] == [("invalid", "完成结果已被会话压缩摘要掉")]
    assert (summarized["hits"], summarized["tailReads"], summarized["record"]) == (0, 0, None)


def test_history_keeps_tasks_whose_end_survives_the_compaction() -> None:
    past = {"raw": {"id": "r1", "type": "custom_message", "customType": "task-prune.retention", "content": "旧", "display": True, "details": {"kind": "committed", "trigger": "in_progress", "tasks": [{"key": "k1", "id": 1, "text": "历史任务", "type": "explore", "completion": "历史的结论", "anchorCallId": "c_in_old", "doneCallId": "c_done_old", "startId": "e2", "endId": "end1", "changes": []}], "omitted": ["e2"], "replaced": [], "disclosed": 0, "netTokens": 50000, "chains": 1}}}
    end = {"raw": {"id": "end1", "type": "message", "message": {"role": "toolResult", "toolCallId": "c_done_old", "content": [{"type": "text", "text": "#1 → done"}]}}}
    fresh = [turn("a1", added("c_add2", 2, "第二个")), *task(2, "2", 160000, "结论二"), turn("a9", added("c_add3", 3, "z"))]
    cut = {"id": "cut", "compaction": True, "firstKept": "ask"}
    kept = drive("evaluate", {"steps": [user(), past, {"id": "ask", "user": "继续"}, end, cut, *fresh]})
    assert "## 已完成任务 #1 — 历史任务" in kept["text"] and "完成描述:历史的结论" in kept["text"] and "结论二" in kept["text"]
    summarized = drive("evaluate", {"steps": [user(), past, end, {"id": "ask", "user": "继续"}, cut, *fresh]})
    assert "历史任务" not in summarized["text"] and "结论二" in summarized["text"]


def test_rolling_retention_leaves_one_message_with_history() -> None:
    steps = [user(), turn("a0", added("c_add1", 1, "x"), added("c_add2", 2, "y"), added("c_add3", 3, "z")), *task(1, "1", 160000, "结论一"), *task(2, "2", 160000, "结论二"), *task(3, "3", 160000, "结论三"), turn("a9", added("c_add4", 4, "w"))]
    out = session(steps)
    assert len(retentions(out)) == 1
    assert all(note in retentions(out)[0]["text"] for note in ("结论一", "结论二", "结论三"))
    assert [t["drafts"][-1] for t in out["turns"] if t["drafts"] and t["drafts"][-1] == "custom_message"] == ["custom_message"] * 3
    history = drive("retention", {"tasks": [{"id": n, "text": f"t{n}", "completion": f"结论{n}。补充", "startId": "s", "endId": "e", "doneCallId": "c", "changes": []} for n in range(1, 13)], "keep": 10})
    assert history["text"].count("## 已完成任务") == 10 and "- 已完成任务 #1 — t1:结论1" in history["text"] and "- 已完成任务 #2 — t2:结论2" in history["text"]


def test_idle_trigger_is_off_by_default_and_reset_by_user_message() -> None:
    tail = [turn("a5", heavy("c_x", 10, "read")), turn("a6", heavy("c_y", 10, "read")), turn("a7", heavy("c_z", 10, "read"))]
    steps = [user(), turn("a1", added("c_add1", 1, "x")), *task(1, "1", 160000, "c"), *tail]
    on = {"requirePressure": True, "idleTurns": 2}
    def pruned_at(given: list[dict], **payload) -> int | None:
        return next((at for at, turn_result in enumerate(session(given, **payload)["turns"]) if turn_result["drafts"] and turn_result["drafts"][-1] == "custom_message"), None)

    assert pruned_at(steps) is None
    assert pruned_at(steps, settings=on, water=500000) == 6
    assert pruned_at(steps, settings=on, water=1000) is None
    assert pruned_at(steps, settings={"idleTurns": 2}, water=500000) is None
    assert pruned_at([*steps[:5], tail[0], user("追问"), *tail[1:]], settings=on, water=500000) == 7


def test_add_triggers_evaluation_and_disabled_policy_does_nothing() -> None:
    steps = [user(), turn("a1", added("c_add1", 1, "x")), *task(1, "1", 160000, "c"), turn("a5", added("c_add2", 2, "y"))]
    assert drive("evaluate", {"steps": steps, "trigger": "add"})["record"]["tasks"][0]["id"] == 1
    off = session(steps, settings={"enabled": False})
    assert off["turns"][-1]["drafts"] == [] and "a1big" in view_ids(off)


def test_missing_result_keeps_its_assistant() -> None:
    out = session([user(), turn("a1", added("c_add1", 1, "x")), turn("a2", marked("c_in1", 1, "in_progress")), turn("a3", heavy("c_big")), turn("a4", marked("c_done1", 1, "done", "c"), call("c_abort", "read", {}, missing=True)), turn("a5", added("c_add2", 2, "y"))])
    assert [item["id"] for item in verdicts(out, "pruned")] == [1] and "a4" in view_ids(out) and out["orphans"] == 0


def test_pairing_self_check_rejects_inconsistent_sets() -> None:
    steps = [user(), turn("a1", call("c1", "read", {}, "x"), call("c2", "read", {}, "y"))]
    assert drive("pairing", {"steps": steps, "omit": [1]})["ok"] is False
    assert drive("pairing", {"steps": steps, "omit": [2]})["ok"] is False
    assert drive("pairing", {"steps": steps, "omit": [1, 2, 3]})["ok"] is True
    assert drive("pairing", {"steps": steps, "replace": [2]})["ok"] is True
    assert drive("pairing", {"steps": steps, "omit": [1, 2, 3], "replace": [2]})["ok"] is False


def test_malformed_ledger_entries_are_skipped() -> None:
    steps = [user(), {"raw": {"type": "custom", "customType": "todo-op", "data": "garbage"}}, {"raw": {"type": "custom", "customType": "todo-op", "data": {"op": "status", "id": "x", "status": "done"}}}, {"raw": {"type": "custom", "customType": "task-prune", "data": {"kind": "evaluation"}}}, {"raw": {"type": "custom_message", "customType": "task-prune.retention", "content": "旧", "display": True, "details": {"kind": "weird"}}}]
    ledger = drive("fold", {"steps": steps})["ledger"]
    assert (ledger["candidates"], ledger["retentionIds"], ledger["committed"]) == ([], ["e5"], 0)
    report = session([user(), turn("a1", added("c_add1", 1, "x"))])["report"]
    assert "候选 0 个待评估" in report and "尚未评估" in report


def test_estimate_tokens_counts_wide_chars_and_ascii_runs() -> None:
    assert drive("estimate", {"text": "abcd" * 10})["tokens"] == 10
    assert drive("estimate", {"text": "中" * 7})["tokens"] == 7
    assert drive("estimate", {"text": "ab中" * 4})["tokens"] == 6
    assert drive("estimate", {"text": "😀"})["tokens"] == 1


def test_policy_defaults_and_overrides() -> None:
    defaults = drive("policy", {"settings": {}, "window": 1000000})["policy"]
    assert (defaults["enabled"], defaults["minNetTokens"], defaults["historyKeep"], defaults["requirePressure"], defaults["idleTurns"], defaults["peakBudgetTokens"]) == (True, 30000, 10, False, 0, 300000)
    custom = drive("policy", {"settings": {"minNetTokens": 5, "historyKeep": 2, "peakBudgetTokens": None, "bashWritePatterns": ["(", "cat"]}, "window": 200000})["policy"]
    assert (custom["minNetTokens"], custom["historyKeep"], custom["peakBudgetTokens"], len(custom["bashWrites"])) == (5, 2, None, 1)
    assert drive("policy", {"settings": {}, "window": 400000})["policy"]["peakBudgetTokens"] == 200000


def test_presence_signal_gates_todo_completion() -> None:
    out = session([user()], todoProbe=True)
    assert out["presentAfterLoad"] == 1 and "补 completion" in out["todoDoneWhilePresent"]
    assert out["presentAfterShutdown"] == 0 and out["todoDoneAfterShutdown"] == "#1 → done"


def test_report_tells_candidates_and_last_evaluation() -> None:
    out = session([user(), turn("a1", added("c_add1", 1, "x")), *task(1, "1", 20000, "c"), turn("a5", added("c_add2", 2, "y"))])
    assert [(item["verdict"], item["reason"].endswith("不足 30000")) for item in verdicts(out, "deferred")] == [("deferred", True)]
    assert "候选 1 个待评估" in out["report"] and "推迟 1" in out["report"] and "进行中" not in out["report"]
    assert out["turns"][-1]["drafts"] == ["custom"]


def test_zero_completion_and_disclosure_render_gracefully() -> None:
    out = session([user(), turn("a1", added("c_add1", 1, "x")), turn("a2", marked("c_in1", 1, "in_progress")), turn("a3", heavy("c_big")), {"raw": {"type": "custom_message", "customType": "other.extension", "content": "别的扩展的提醒", "display": True}}, {"raw": {"id": "notice", "type": "custom_message", "customType": "bg-notice", "content": "[bg] task 20261128090000-1-abcd exited (code 1): npm test\nlog: ~/.agents/tasks/20261128090000-1-abcd.log", "display": True}}, turn("a4", marked("c_done1", 1, "done")), turn("a5", added("c_add2", 2, "y"))])
    assert [item["id"] for item in verdicts(out, "pruned")] == [1]
    text = retentions(out)[0]["text"]
    assert "完成描述:(无)" in text
    assert text.endswith("披露:一并剪掉不属于上述任务的条目 2 条(类型与首句):\n- other.extension — 别的扩展的提醒\n- bg-notice — [bg] task 20261128090000-1-abcd exited (code 1): npm test")
    assert "notice" not in [item["id"] for item in out["view"] if item["role"] == "custom_message"]
