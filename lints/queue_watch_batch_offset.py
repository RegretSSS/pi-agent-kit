#!/usr/bin/env python3
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TEMPLATE = ROOT / "skills" / "queue-watch" / "template.js"
TRIGGERS = [f"[2026-11-05 21:00:0{n}] bounce hit{n}" for n in range(1, 6)]
LOG = ["[ok] quiet", *TRIGGERS, "[ok] tail"]
ROUNDS = [("0", ["EXIT=0", *TRIGGERS[:3], "NEW_TOTAL=4"], "0"), ("4", ["EXIT=0", *TRIGGERS[3:], "NEW_TOTAL=6"], "4")]


def window(root: Path, offset: str) -> tuple[list[str], str]:
    source = TEMPLATE.read_text(encoding="utf-8")
    match = re.search(r"const WATCH_BASH = `([^`]+)`", source, re.DOTALL)
    if match is None:
        raise RuntimeError("WATCH_BASH 模板串没找到(template 结构漂移)")
    log, offset_file = root / "watch.log", root / "watch.offset"
    log.write_text("".join(line + "\n" for line in LOG), encoding="utf-8")
    offset_file.write_text(offset, encoding="utf-8")
    named = {
        "${OFFSET_FILE}": str(offset_file),
        "${WATCH_LOG}": str(log),
        "${LINE_ANCHOR}": r"^\[[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9:]{8}\] ",
        "${TRIGGER_RE}": "FAILED|bounce|registry-pruned",
        "${WINDOW_LOOPS}": "1",
        "${LOOP_SLEEP_S}": "0",
    }
    bash = match.group(1)
    for name, value in named.items():
        bash = bash.replace(name, value)
    result = subprocess.run(["bash", "-c", bash.replace("\\\\n", "\\n")], capture_output=True, text=True, timeout=30)
    return result.stdout.splitlines(), offset_file.read_text(encoding="utf-8").strip()


def lint() -> list[str]:
    problems = []
    try:
        with tempfile.TemporaryDirectory(prefix="kit-queue-watch-") as tmp:
            for offset, expected, kept in ROUNDS:
                got, after = window(Path(tmp), offset)
                if got != expected:
                    problems.append(f"queue_watch_batch_offset: 偏移 {offset} 起的一窗应带回 {expected},实际 {got}——NEW_TOTAL 越过没交付的匹配时,主 agent 确认以后同一窗里第四条起永远不再上报(12-09 审计第 1 条)")
                if after != kept:
                    problems.append(f"queue_watch_batch_offset: 偏移文件在未确认时被动了:应为 {kept},实际 {after}")
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as error:
        problems.append(f"queue_watch_batch_offset: 重放没跑起来: {error}")
    return problems


if __name__ == "__main__":
    found = lint()
    for item in found:
        print(item)
    print("queue_watch_batch_offset: ok" if not found else "")
    sys.exit(1 if found else 0)
