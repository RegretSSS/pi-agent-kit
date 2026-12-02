#!/usr/bin/env python3
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "task_prune_prunes_kept_tail"
FIXED = "ledger.horizon = keptFrom(branch, index, entry.firstKeptEntryId)"
BROKEN = "ledger.horizon = index + 1"
STEPS = [
    {"user": "开工"},
    {"id": "a1", "calls": [{"id": "c1", "name": "todo", "args": {"action": "add", "text": "x"}, "ops": [{"op": "add", "id": 1, "text": "x"}]}]},
    {"id": "a2", "calls": [{"id": "c2", "name": "todo", "args": {"action": "status", "id": 1, "status": "in_progress"}, "ops": [{"op": "status", "id": 1, "status": "in_progress", "callId": "c2"}]}]},
    {"id": "a3", "calls": [{"id": "c3", "name": "read", "args": {}, "result": {"fill": 160_000}}]},
    {"id": "a4", "calls": [{"id": "c4", "name": "todo", "args": {"action": "status", "id": 1, "status": "done", "completion": "c"}, "ops": [{"op": "status", "id": 1, "status": "done", "callId": "c4"}]}]},
    {"id": "cut", "compaction": True, "firstKept": "a3"},
    {"id": "a5", "calls": [{"id": "c5", "name": "todo", "args": {"action": "add", "text": "y"}, "ops": [{"op": "add", "id": 2, "text": "y"}]}]},
]


def replay(root: Path) -> dict:
    result = subprocess.run(["node", "--experimental-strip-types", str(root / "tests" / "task_prune_driver.mjs"), "cold", json.dumps({"steps": STEPS}, ensure_ascii=False)], capture_output=True, text=True, cwd=root, timeout=120)
    if result.returncode != 0:
        raise RuntimeError(result.stderr[-800:])
    return json.loads(result.stdout)


def deviations(out: dict) -> list[str]:
    found = []
    verdicts = [(item["verdict"], item.get("reason")) for item in out["verdicts"]]
    if verdicts != [("pruned", None)]:
        found.append(f"完成结果落在压缩保留尾段里的任务被判成 {verdicts}——pi 压缩后,从首个保留条目到压缩点之间的条目仍在模型视图里;判作废会让这段过程永远剪不掉,候选还被永久移出")
    record = out["record"]
    if record and (record["tasks"][0]["startId"] != "a3" or record["omitted"] != ["a3", "e6", "a4", "e8"]):
        found.append(f"保留尾段里的过程要整段剪掉,起点落在首个保留条目上: startId {record['tasks'][0]['startId']}、省略 {record['omitted']}")
    return found


def reverted(source: str) -> list[str]:
    with tempfile.TemporaryDirectory(prefix="kit-prune-tail-") as tmp:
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
        found.append("把起点还原成「压缩之后」再重放,坏行为没有重现——这条 lint 抓不住它要抓的问题")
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
