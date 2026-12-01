#!/usr/bin/env python3
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DRIVER = ROOT / "tests" / "task_prune_driver.mjs"
NAME = "task_prune_carried_anchor_not_held"


def call(cid: str, name: str, args: dict, result: str | dict = "", ops: list | None = None) -> dict:
    return {"id": cid, "name": name, "args": args, "result": result, "ops": ops or []}


def turn(tid: str, *calls: dict) -> dict:
    return {"id": tid, "calls": list(calls)}


def added(cid: str, n: int, text: str) -> dict:
    return call(cid, "todo", {"action": "add", "text": text}, "ok", [{"op": "add", "id": n, "text": text}])


def marked(cid: str, n: int, status: str, completion: str | None = None) -> dict:
    op: dict = {"op": "status", "id": n, "status": status, "callId": cid}
    args: dict = {"action": "status", "id": n, "status": status}
    if completion:
        op["completion"] = completion
        args["completion"] = completion
    return call(cid, "todo", args, "ok", [op])


STEPS = [
    {"user": "开工"},
    turn("a1", added("c1", 1, "摸清调用链"), added("c2", 2, "小任务")),
    turn("a2", marked("c3", 1, "in_progress")),
    turn("a3", call("c4", "read", {}, {"fill": 160_000})),
    turn("a4b", marked("c5", 1, "done", "结论"), marked("c6", 2, "in_progress")),
    turn("a5", call("c7", "read", {}, {"fill": 2000})),
    turn("a6", marked("c8", 2, "done", "小任务完成")),
    turn("a7", added("c9", 3, "z")),
]


def replay() -> dict:
    result = subprocess.run(["node", "--experimental-strip-types", str(DRIVER), "session", json.dumps({"steps": STEPS}, ensure_ascii=False)], capture_output=True, text=True, cwd=ROOT, timeout=120)
    if result.returncode != 0:
        raise RuntimeError(result.stderr[-800:])
    return json.loads(result.stdout)


def problems() -> list[str]:
    out = replay()
    found = []
    pruned = [item["id"] for turn_result in out["turns"] for item in turn_result["verdicts"] or [] if item["verdict"] == "pruned"]
    if pruned != [1, 2]:
        found.append(f"开工调用已被前一次剪裁省略的任务(#2)应当直接剪掉,不被最小净回收扣留——否则它的过程永远留在视图里: 实剪 {pruned}")
    view = [item["id"] for item in out["view"]]
    if {"a4b", "a5", "a6"} & set(view):
        found.append(f"被顺带剪掉起点的任务完成后,其过程条目仍在视图里: {sorted({'a4b', 'a5', 'a6'} & set(view))}")
    if out["orphans"]:
        found.append(f"顺带剪裁后配对破了: 孤儿结果 {out['orphans']} 条")
    return found


def main() -> int:
    if not DRIVER.exists():
        print(f"{NAME}: {DRIVER} 不存在")
        return 1
    try:
        found = problems()
    except (RuntimeError, json.JSONDecodeError, KeyError, subprocess.TimeoutExpired) as error:
        print(f"{NAME}: 执行失败: {error}")
        return 1
    for item in found:
        print(f"{NAME}: {item}")
    print(f"{NAME}: ok" if not found else "")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
