#!/usr/bin/env python3
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "task_prune_discloses_each_message"
FIXED = "disclosed.push(disclosureLine(entry));"
BROKEN = "disclosed.push(String(disclosed.length + 1));"
NOTICE = "[bg] task 20261128090000-1-abcd exited (code 1): npm test"


def call(cid: str, name: str, args: dict, result: str | dict = "", ops: list | None = None) -> dict:
    return {"id": cid, "name": name, "args": args, "result": result, "ops": ops or []}


def turn(tid: str, *calls: dict) -> dict:
    return {"id": tid, "calls": list(calls)}


def marked(cid: str, n: int, status: str, completion: str | None = None) -> dict:
    op: dict = {"op": "status", "id": n, "status": status, "callId": cid}
    args: dict = {"action": "status", "id": n, "status": status}
    if completion:
        op["completion"] = completion
        args["completion"] = completion
    return call(cid, "todo", args, "ok", [op])


STEPS = [
    {"user": "开工"},
    turn("a0", call("c_add1", "todo", {"action": "add", "text": "跑测试"}, "ok", [{"op": "add", "id": 1, "text": "跑测试"}])),
    turn("a1", marked("c_in1", 1, "in_progress")),
    turn("a2", call("c_big", "read", {}, {"fill": 160_000})),
    {"id": "notice", "raw": {"type": "custom_message", "customType": "bg-notice", "content": f"{NOTICE}\nlog: ~/.agents/tasks/20261128090000-1-abcd.log", "display": True}},
    turn("a3", marked("c_done1", 1, "done", "测试没过")),
    turn("a4", call("c_add2", "todo", {"action": "add", "text": "下一步"}, "ok", [{"op": "add", "id": 2, "text": "下一步"}])),
]


def replay(root: Path) -> dict:
    result = subprocess.run(["node", "--experimental-strip-types", str(root / "tests" / "task_prune_driver.mjs"), "session", json.dumps({"steps": STEPS}, ensure_ascii=False)], capture_output=True, text=True, cwd=root, timeout=120)
    if result.returncode != 0:
        raise RuntimeError(result.stderr[-800:])
    return json.loads(result.stdout)


def deviations(out: dict) -> list[str]:
    found = []
    notes = [item for item in out["view"] if item["role"] == "custom_message"]
    retentions = [item.get("text", "") for item in notes if "任务边界保留段" in item.get("text", "")]
    kept = retentions[0] if len(retentions) == 1 else ""
    shown = [line for text in retentions for line in text.splitlines() if line.startswith("披露") or line.startswith("- bg")]
    if not kept.endswith(f"披露:一并剪掉不属于上述任务的条目 1 条(类型与首句):\n- bg-notice — {NOTICE}"):
        found.append(f"区间里别的扩展的消息被一并剪掉时,保留消息要逐条列出类型与首句——只报条数,别的任务的失败句柄与失败状态就从模型视图里消失: 保留消息 {len(retentions)} 条,披露行 {shown}")
    if any(item["id"] == "notice" for item in notes):
        found.append("被披露的那条通知本身应已离场(它的内容以一行披露留在保留消息里)")
    return found


def reverted(source: str) -> list[str]:
    with tempfile.TemporaryDirectory(prefix="kit-prune-disclose-") as tmp:
        root = Path(tmp)
        (root / "extensions").mkdir()
        (root / "tests").mkdir()
        (root / "extensions" / "task-prune.ts").write_text(source.replace(FIXED, BROKEN))
        for name in ("task_prune_driver.mjs", "typebox_shim.mjs"):
            shutil.copy(ROOT / "tests" / name, root / "tests" / name)
        return deviations(replay(root))


def problems() -> list[str]:
    found = deviations(replay(ROOT))
    source = (ROOT / "extensions" / "task-prune.ts").read_text()
    if FIXED not in source:
        return [*found, f"extensions/task-prune.ts 里找不到 {FIXED!r}——写法变了,本 lint 的还原串要跟着改"]
    if not reverted(source):
        found.append("把披露还原成「只留条数」再重放,坏行为没有重现——这条 lint 抓不住它要抓的问题")
    return found


def main() -> int:
    if not (ROOT / "tests" / "task_prune_driver.mjs").exists():
        print(f"{NAME}: tests/task_prune_driver.mjs 不存在")
        return 1
    try:
        found = problems()
    except (RuntimeError, json.JSONDecodeError, KeyError, IndexError, OSError, subprocess.TimeoutExpired) as error:
        print(f"{NAME}: 执行失败: {error}")
        return 1
    for item in found:
        print(f"{NAME}: {item}")
    print(f"{NAME}: ok" if not found else "")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
