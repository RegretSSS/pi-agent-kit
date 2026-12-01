#!/usr/bin/env python3
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DRIVER = ROOT / "tests" / "task_prune_driver.mjs"
NAME = "task_prune_evaluation_always_recorded"


def call(cid: str, name: str, args: dict, result: str | dict = "", ops: list | None = None) -> dict:
    return {"id": cid, "name": name, "args": args, "result": result, "ops": ops or []}


def steps(fill: int) -> list[dict]:
    added = [call("c1", "todo", {"action": "add", "text": "x"}, "ok", [{"op": "add", "id": 1, "text": "x"}]), call("c2", "todo", {"action": "add", "text": "y"}, "ok", [{"op": "add", "id": 2, "text": "y"}])]
    started = call("c3", "todo", {"action": "status", "id": 1, "status": "in_progress"}, "ok", [{"op": "status", "id": 1, "status": "in_progress", "callId": "c3"}])
    finished = call("c4", "todo", {"action": "status", "id": 1, "status": "done", "completion": "结论"}, "ok", [{"op": "status", "id": 1, "status": "done", "callId": "c4"}])
    return [{"user": "开工"}, {"id": "a1", "calls": added}, {"id": "a2", "calls": [started]}, {"id": "a3", "calls": [call("c5", "read", {}, {"fill": fill})]}, {"id": "a4", "calls": [finished]}]


def drive(fill: int) -> list[str]:
    result = subprocess.run(["node", "--experimental-strip-types", str(DRIVER), "evaluate", json.dumps({"steps": steps(fill)}, ensure_ascii=False)], capture_output=True, text=True, cwd=ROOT, timeout=120)
    if result.returncode != 0:
        raise RuntimeError(result.stderr[-800:])
    return json.loads(result.stdout)["drafts"]


def problems() -> list[str]:
    found = []
    pruned = drive(160_000)
    if pruned[-2:] != ["custom", "custom_message"]:
        found.append(f"剪成了却没按「评估记录、保留消息」收尾: {pruned}")
    if not pruned[:-2] or not all(item.endswith(":null") for item in pruned[:-2]):
        found.append(f"省略编辑应全部排在最前: {pruned}")
    deferred = drive(2000)
    if deferred != ["custom"]:
        found.append(f"没剪成也要落评估记录(且只落它)——否则 /prune 的最近评估滞后一轮: {deferred}")
    return found


def main() -> int:
    if not DRIVER.exists():
        print(f"{NAME}: {DRIVER} 不存在")
        return 1
    try:
        found = problems()
    except (RuntimeError, json.JSONDecodeError, subprocess.TimeoutExpired) as error:
        print(f"{NAME}: 执行失败: {error}")
        return 1
    for item in found:
        print(f"{NAME}: {item}")
    print(f"{NAME}: ok" if not found else "")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
