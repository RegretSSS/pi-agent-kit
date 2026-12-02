#!/usr/bin/env python3
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DRIVER = ROOT / "tests" / "task_prune_driver.mjs"
NAME = "task_prune_skips_cold_history"
STEPS = [
    {"user": "开工"},
    {"id": "a1", "calls": [{"id": "c1", "name": "todo", "args": {"action": "add", "text": "x"}, "ops": [{"op": "add", "id": 1, "text": "x"}]}]},
    {"id": "a2", "calls": [{"id": "c2", "name": "todo", "args": {"action": "status", "id": 1, "status": "in_progress"}, "ops": [{"op": "status", "id": 1, "status": "in_progress", "callId": "c2"}]}]},
    {"id": "a3", "calls": [{"id": "c3", "name": "read", "args": {}, "result": {"fill": 160_000}}]},
    {"compaction": True, "firstKept": "a3"},
    {"id": "a4", "calls": [{"id": "c4", "name": "read", "args": {}, "result": {"fill": 160_000}}]},
    {"id": "a5", "calls": [{"id": "c5", "name": "todo", "args": {"action": "status", "id": 1, "status": "done", "completion": "c"}, "ops": [{"op": "status", "id": 1, "status": "done", "callId": "c5"}]}]},
    {"id": "a6", "calls": [{"id": "c6", "name": "todo", "args": {"action": "add", "text": "y"}, "ops": [{"op": "add", "id": 2, "text": "y"}]}]},
]


def replay() -> dict:
    result = subprocess.run(["node", "--experimental-strip-types", str(DRIVER), "cold", json.dumps({"steps": STEPS}, ensure_ascii=False)], capture_output=True, text=True, cwd=ROOT, timeout=120)
    if result.returncode != 0:
        raise RuntimeError(result.stderr[-800:])
    return json.loads(result.stdout)


def problems() -> list[str]:
    out = replay()
    found = []
    if out["hits"] != 0:
        found.append(f"评估读了 {out['hits']} 次首个保留条目之前条目的正文——session-trim 把窗口外的 content 做成访问即回读,每次评估都会把整条分支的冷 assistant 消息读回一遍再被重裁(aicontest 那种会话一次几秒、几百 MB);首个保留条目之前的条目不在模型视图里,索引只该从那里起建")
    if [item["verdict"] for item in out["verdicts"]] != ["pruned"]:
        found.append(f"跳过冷条目后,保留尾段里与压缩之后的候选仍应照常剪: {out['verdicts']}")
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
