#!/usr/bin/env python3
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DRIVER = ROOT / "tests" / "compact_tool_driver.mjs"
INDEXED = "<fold-index>\n- topic | m1-m2 | key fact\n</fold-index>\n正文"
PLAIN = "只有正文"


def wake(summary: str | None) -> str:
    payload = {"reason": "threshold", "willRetry": False, "sessionFile": "/x.jsonl"}
    if summary is not None:
        payload["summary"] = summary
    result = subprocess.run(
        ["node", "--experimental-strip-types", str(DRIVER), "wakeup", json.dumps(payload, ensure_ascii=False)],
        capture_output=True,
        text=True,
        cwd=ROOT,
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip()[:300] or "无输出")
    return json.loads(result.stdout)["sent"][0]


def lint() -> list[str]:
    try:
        indexed, plain = wake(INDEXED), wake(PLAIN)
    except (RuntimeError, KeyError, IndexError) as error:
        return [f"compact_wake_follows_the_summary: compact 工具的驱动没跑起来,唤醒词无从核对: {error}"]
    problems = []
    if "按摘要头部的 fold-index" not in indexed:
        problems.append("compact_wake_follows_the_summary: 摘要带 fold-index,唤醒词却没让模型按它定位——醒来第一件事应按摘要索引恢复状态而非重新摸索")
    if "按摘要头部的" in plain:
        problems.append("compact_wake_follows_the_summary: 摘要里没有 fold-index,唤醒词仍说「按摘要头部的 fold-index」——指令要求的索引摘要未必照办,模型照着找不到的东西摸索(12-09 审计第 7 条)")
    for fragment in ("摘要里没有 fold-index", "/x.jsonl", "read/grep"):
        if fragment not in plain:
            problems.append(f"compact_wake_follows_the_summary: 摘要缺索引时唤醒词没有给恢复入口,缺「{fragment}」")
    return problems


if __name__ == "__main__":
    found = lint()
    for item in found:
        print(item)
    print("compact_wake_follows_the_summary: ok" if not found else "")
    sys.exit(1 if found else 0)
