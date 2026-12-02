#!/usr/bin/env python3
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "task_prune_chain_keeps_every_member"
FIXED = "[...chain.flatMap((item) => item.members), ...plan.members]"
BROKEN = "chain.flatMap((item) => item.members)"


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


def task(n: int, cid: str, fill: int, completion: str) -> list[dict]:
    return [turn(f"a{cid}in", marked(f"c_in_{cid}", n, "in_progress")), turn(f"a{cid}big", call(f"c_big_{cid}", "read", {}, {"fill": fill})), turn(f"a{cid}done", marked(f"c_done_{cid}", n, "done", completion))]


STEPS = [
    {"user": "开工"},
    turn("a0", added("c_add1", 1, "摸清调用链"), added("c_add2", 2, "改汇率")),
    *task(1, "1", 80_000, "结论一"),
    {"user": "顺便看看测试"},
    *task(2, "2", 80_000, "结论二"),
    turn("a9", added("c_add3", 3, "z")),
]


def replay(root: Path) -> dict:
    result = subprocess.run(["node", "--experimental-strip-types", str(root / "tests" / "task_prune_driver.mjs"), "session", json.dumps({"steps": STEPS}, ensure_ascii=False)], capture_output=True, text=True, cwd=root, timeout=120)
    if result.returncode != 0:
        raise RuntimeError(result.stderr[-800:])
    return json.loads(result.stdout)


def deviations(out: dict) -> list[str]:
    found = []
    pruned = [item["id"] for turn_result in out["turns"] for item in turn_result["verdicts"] or [] if item["verdict"] == "pruned"]
    notes = [item["text"] for item in out["view"] if item["role"] == "custom_message"]
    if pruned != [1, 2] or len(notes) != 1 or not all(note in notes[0] for note in ("结论一", "结论二")):
        found.append(f"被用户插话隔开的两个小任务串成一簇过门槛后,裁决与保留消息要记全两个任务——少记的那个区间已被剪掉,完成描述就无处可寻: 实剪 {pruned}、保留消息 {len(notes)} 条")
    if {"a1big", "a2big"} & {item["id"] for item in out["view"]} or out["orphans"]:
        found.append(f"成簇后的两个区间都该离场且配对完整: 仍在视图 {sorted({'a1big', 'a2big'} & {item['id'] for item in out['view']})}、孤儿结果 {out['orphans']} 条")
    return found


def reverted(source: str) -> list[str]:
    with tempfile.TemporaryDirectory(prefix="kit-prune-chain-") as tmp:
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
        found.append("把合并方案的成员还原成「只有前面的簇」再重放,坏行为没有重现——这条 lint 抓不住它要抓的问题")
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
