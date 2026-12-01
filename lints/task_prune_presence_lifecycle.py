#!/usr/bin/env python3
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "task_prune_presence_lifecycle"


def violations(prune_source: str, todo_source: str) -> list[str]:
    found = []
    factory = prune_source.find("export default async function (pi: ExtensionAPI) {")
    publish = prune_source.find("\n\tpublishPresence(token, true);")
    first_hook = prune_source.find("pi.on(")
    if factory == -1 or not factory < publish < first_hook:
        found.append("在场信号没有在工厂函数体顶层发布——todo 的 execute 同步读它,必须模块一加载就生效")
    if 'pi.on("session_shutdown", async () => publishPresence(token, false));' not in prune_source:
        found.append("session_shutdown 没有撤回在场信号——reload/quit/new/resume/fork 时旧 runner 收到的是 shutdown,不撤会让已卸载的实例仍让 todo 拒收 done")
    if "doneRequirement(completionPolicy(pi.getSettings?.()), taskPrunePresent())" not in todo_source:
        found.append("todo 的 done 没有按「在场才要求 completion」判——task-prune 不在场时仍拒收,或在场时收不到完成描述")
    finish = re.search(r"const finish = \(id: number, action: string\)[^{]*\{(.{0,1200}?)\n\t+\};", todo_source, re.DOTALL)
    if not finish or "if (required && !given) return fail(" not in finish.group(1):
        found.append("finish 里缺「要求了却没给 completion 就拒收」的闸——缺了完成任务就没有保留段可写的结论")
    return found


def main() -> int:
    prune = ROOT / "extensions" / "task-prune.ts"
    todo = ROOT / "extensions" / "todo.ts"
    if not prune.exists() or not todo.exists():
        print(f"{NAME}: extensions/task-prune.ts 或 extensions/todo.ts 不存在")
        return 1
    found = violations(prune.read_text(errors="ignore"), todo.read_text(errors="ignore"))
    if found:
        print(f"{NAME}: {len(found)} 处违规")
        for item in found:
            print(f"  - {item}")
        return 1
    print(f"{NAME}: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
