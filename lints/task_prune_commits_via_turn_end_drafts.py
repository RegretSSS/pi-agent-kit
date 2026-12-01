#!/usr/bin/env python3
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "task_prune_commits_via_turn_end_drafts"
HANDLER = re.compile(r'pi\.on\("(\w+)", async \([^)]*\) => \{\n(.{0,2500}?)\n\t\}\);', re.DOTALL)


def violations(source: str) -> list[str]:
    found = []
    handlers = {match.group(1): match.group(2) for match in HANDLER.finditer(source)}
    if "turn_end" not in handlers:
        found.append("缺 turn_end 处理器——任务级剪裁的提交点只有回合结束的 boundary")
    else:
        body = handlers["turn_end"]
        if not re.search(r"return \{ entries: \[\.\.\.event\.entries, ", body):
            found.append("turn_end 没有带回 event.entries——pi 的 emitBoundary 用处理器返回值替换累计条目,不带回就吞掉别的扩展在同一 boundary 写的条目")
        if re.search(r"\bcontinue:\s*true", body):
            found.append("turn_end 返回 continue——剪裁不该再触发一轮模型调用")
        if not re.search(r"if \(!policy\.enabled \|\| compacting\) return;", body):
            found.append("turn_end 未经 compacting 闸——压缩进行中落编辑,目标条目可能正被压缩改写")
    stray = [name for name, body in handlers.items() if name != "turn_end" and re.search(r"return \{ entries", body)]
    if stray:
        found.append(f"{'/'.join(stray)} 处理器也在写 boundary 条目——提交点只能有一处(turn_end)")
    for call in ("appendContextEdit(", "appendCustomMessageEntry(", "appendCustomEntry("):
        if call in source:
            found.append(f"直接调了 {call}——写入只经 boundary 草稿,pi 先用内存预演校验目标,无效时只是不落盘;直接写没有这层保护")
    return found


def main() -> int:
    path = ROOT / "extensions" / "task-prune.ts"
    if not path.exists():
        print(f"{NAME}: extensions/task-prune.ts 不存在")
        return 1
    found = violations(path.read_text(errors="ignore"))
    if found:
        print(f"{NAME}: {len(found)} 处违规")
        for item in found:
            print(f"  - {item}")
        return 1
    print(f"{NAME}: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
