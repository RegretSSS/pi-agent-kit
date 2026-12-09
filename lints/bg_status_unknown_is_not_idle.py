#!/usr/bin/env python3
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DRIVER = ROOT / "tests" / "bg_tools_driver.mjs"
NO_KIT = ["consume", "steer", "get", "list"]
NO_LIST = ["consume", "steer", "get", "kit-workflow", "kit-schedule"]
CALL = [{"tool": "bg_status", "params": {"until": "idle"}}]
JOURNAL = [{"index": 0, "ok": True, "text": "a"}]
CASES = [
    ("RPC 不可达而本会话 journal 里有 run", {"features": NO_KIT, "upstream": {"list": {"agents": []}}, "journal": JOURNAL}, ["wf:wf_test1234"]),
    ("子代理快照通道不应", {"features": NO_LIST, "upstream": {"workflow_list": {"runs": []}}}, ["agent"]),
    ("RPC 不可达而没有 run 的记录", {"features": NO_KIT, "upstream": {"list": {"agents": []}}}, None),
]


def idle(root: Path, payload: dict) -> dict:
    home = root / "home"
    home.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        ["node", "--experimental-strip-types", str(DRIVER), str(root), "tools", json.dumps({**payload, "calls": CALL}, ensure_ascii=False)],
        capture_output=True,
        text=True,
        cwd=ROOT,
        env=dict(os.environ, HOME=str(home)),
        timeout=60,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip()[-400:] or "无输出")
    return json.loads(result.stdout)["results"][0]


def lint() -> list[str]:
    problems = []
    try:
        with tempfile.TemporaryDirectory(prefix="kit-bg-idle-") as tmp:
            for at, (name, payload, unknown) in enumerate(CASES):
                got = idle(Path(tmp) / f"case{at}", payload)
                details = got["details"]
                if unknown is None:
                    if details.get("idle") is not True:
                        problems.append(f"bg_status_unknown_is_not_idle: {name}——没有可等的东西,应回已空闲,实际 idle={details.get('idle')}")
                elif details.get("idle") is not False or details.get("unknown") != unknown:
                    problems.append(f"bg_status_unknown_is_not_idle: {name}——查不到不等于空闲,应回未能确认(idle=false、unknown={unknown}),实际 idle={details.get('idle')}、unknown={details.get('unknown')};等待方据「已空闲」收尾,还在跑的后台就此脱手(12-09 审计第 3 条)")
    except (RuntimeError, KeyError, IndexError, OSError, subprocess.TimeoutExpired) as error:
        problems.append(f"bg_status_unknown_is_not_idle: 重放没跑起来: {error}")
    return problems


if __name__ == "__main__":
    found = lint()
    for item in found:
        print(item)
    print("bg_status_unknown_is_not_idle: ok" if not found else "")
    sys.exit(1 if found else 0)
