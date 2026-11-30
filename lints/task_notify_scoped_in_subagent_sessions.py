#!/usr/bin/env python3
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def block(source: str, start_pattern: str) -> str:
    match = re.search(start_pattern, source)
    if match is None:
        return ""
    depth = 0
    for index in range(match.start(), len(source)):
        char = source[index]
        if char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth == 0:
                return source[match.start() : index + 1]
    return source[match.start() :]


def violations(source: str) -> list[str]:
    found = []
    if "const SUBAGENT_SESSION_NAME = /#[0-9a-f]{8}$/;" not in source:
        found.append("兜底的名字判别规则变了——pi-subagents 给每个子会话起名 <类型>#<agent id 前 8 位十六进制>,改规则须同时重验 lints/tasks_notify_subagent_real_session.py")
    if 'Symbol.for("pi-subagents.in-child-session")' not in source or "return childSessionRole === undefined ? isSubagentSessionName(" not in source:
        found.append("子会话现职要读 pi-subagents 发布的 globalThis[Symbol.for(\"pi-subagents.in-child-session\")],信号缺失时才退回名字尾巴——被提干成窗口主会话的子会话名字仍带尾巴,只看名字会把它当成子代理(D45)")
    if not re.search(r"export default async function \(pi: ExtensionAPI\) \{\n\tconst childSessionRole = childSessionRoleAtFactory\(\);", source):
        found.append("现职必须在扩展工厂的第一行取(任何 await 之前)并存成常量——子上下文只覆盖工厂期,session_start 时已离开(D45)")
    sweep = block(source, r"\n\tasync function sweep\(\): Promise<void> \{")
    branch = re.search(r"await settleOwnExits\(\);\s*if \(subagentSession\) return;\s*await reapUnownedAndReport\(\);", sweep)
    if branch is None:
        found.append("sweep 必须先按 subagentSession 分流:子代理会话只结算自己创建的任务并 return,不得走到 reapUnownedAndReport")
    if len(re.findall(r"await reapUnownedAndReport\(\)", source)) != 1 or "async function reapUnownedAndReport()" not in source:
        found.append("reapUnownedAndReport 只应在 sweep 分流后被调用一处——别处调用会把回收/孤儿告警带进子代理会话")
    settling = block(source, r"\nfunction settleOwnExits\(\): Promise<TaskRecord\[\]> \{")
    if "reportOwnExits(finished)" not in settling:
        found.append("settleOwnExits 结算后没有通报——结算与通报分家时,bg_* 工具抢先结算会把完成通知吞掉(2026-11-29 实测;行为由 lints/tasks_notify_not_swallowed_by_bg_query.py 守)")
    session_start = block(source, r'pi\.on\("session_start",')
    classify_line = "subagentSession = isSubagentSession(ctx, childSessionRole);"
    if classify_line not in source:
        found.append("session_start 判定子会话必须用工厂期取到的现职(isSubagentSession(ctx, childSessionRole))——只看名字会把被提干的会话当成子代理(D45)")
    classify = session_start.find(classify_line)
    first_maintenance = min((session_start.find(token) for token in ("reapDeadPids(", "sweepOrphanClaims(", "gcExpired(") if token in session_start), default=-1)
    if classify < 0 or (first_maintenance >= 0 and classify > first_maintenance):
        found.append("session_start 必须先判定 subagentSession,再做任何回收/孤儿清理")
    guarded = re.search(r"if \(!subagentSession\) \{[^}]*reapDeadPids\([^}]*sweepOrphanClaims\(\)[^}]*gcExpired\(\)[^}]*\}", session_start, re.DOTALL)
    if guarded is None:
        found.append("session_start 的 reapDeadPids / sweepOrphanClaims / gcExpired 必须整体包在 if (!subagentSession) 里")
    return found


def main() -> int:
    path = ROOT / "extensions" / "tasks.ts"
    if not path.exists():
        print("task_notify_scoped_in_subagent_sessions: extensions/tasks.ts 不存在")
        return 1
    found = violations(path.read_text(errors="ignore"))
    if found:
        print(f"task_notify_scoped_in_subagent_sessions: {len(found)} 处违规")
        for violation in found:
            print(f"  - {violation}")
        return 1
    print("task_notify_scoped_in_subagent_sessions: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
