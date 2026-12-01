#!/usr/bin/env python3
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PROVIDER = "prunesim"
FINAL_TEXT = "TASK_PRUNE_DONE"
BLOB_SIZE = 160_000
RETENTION_HEAD = "[任务边界保留段]"
PLACEHOLDER_HEAD = "[任务级剪裁:"
STUB_TOOL = """import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

export default async function (pi: ExtensionAPI) {
	const { Type } = await import("typebox");
	pi.registerTool({
		name: "blob",
		label: "Blob",
		description: "Returns a large deterministic text marked with the given marker",
		parameters: Type.Object({ marker: Type.String() }),
		async execute(_toolCallId, { marker }) {
			return { content: [{ type: "text", text: `${marker}\\n${"x".repeat(@SIZE@)}` }], details: {} };
		},
	});
}
"""
ADD_ONE = ("todo", {"action": "add", "text": "摸清调用链", "type": "explore"})
ADD_TWO = ("todo", {"action": "add", "text": "写 src/a.ts", "type": "write"})
START_ONE = ("todo", {"action": "status", "id": 1, "status": "in_progress"})
DONE_ONE = ("todo", {"action": "status", "id": 1, "status": "done", "completion": "调用链是 A→B→C,入口在 src/b.ts"})
START_TWO = ("todo", {"action": "status", "id": 2, "status": "in_progress"})
WRITE_TWO = ("write", {"path": "src/a.ts", "content": "a\nb\n"})
DONE_TWO = ("todo", {"action": "status", "id": 2, "status": "done", "completion": "src/a.ts 已写入 2 行"})
ADD_THREE = ("todo", {"action": "add", "text": "下一个任务"})
RUN_A = [ADD_ONE, ADD_TWO, START_ONE, ("blob", {"marker": "BLOB_A"}), DONE_ONE, START_TWO]
RUN_B = [[WRITE_TWO, ("blob", {"marker": "BLOB_B"})], DONE_TWO, ADD_THREE]
RUN_C: list = []


def pi_binary() -> str | None:
    found = shutil.which("pi")
    if found:
        return found
    fallback = Path.home() / ".local" / "bin" / "pi"
    return str(fallback) if fallback.exists() else None


def pi_package_root(pi: str) -> Path | None:
    resolved = Path(pi).resolve()
    for parent in resolved.parents:
        if (parent / "node_modules" / "typebox" / "package.json").exists():
            return parent
    return None


class ScriptedModel(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        body = json.dumps({"object": "list", "data": [{"id": "scripted", "object": "model"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.server.requests.append(raw)
        served = self.server.served
        self.server.served += 1
        step = self.server.script[served] if served < len(self.server.script) else None
        if step is None:
            deltas = [{"role": "assistant", "content": FINAL_TEXT}]
            finish = "stop"
        else:
            calls = step if isinstance(step, list) else [step]
            deltas = [{"role": "assistant", "content": "", "tool_calls": [{"index": at, "id": f"{self.server.tag}_{served}_{at}", "type": "function", "function": {"name": name, "arguments": ""}} for at, (name, _) in enumerate(calls)]}]
            deltas += [{"tool_calls": [{"index": at, "function": {"arguments": json.dumps(arguments, ensure_ascii=False)}}]} for at, (_, arguments) in enumerate(calls)]
            finish = "tool_calls"
        chunks = [{"choices": [{"index": 0, "delta": delta, "finish_reason": None}]} for delta in deltas]
        chunks.append({"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]})
        chunks.append({"choices": [], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})
        body = ("".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def run_session(pi: str, server: ThreadingHTTPServer, workdir: Path, tag: str, script: list, extensions: list[Path], session: Path | None = None) -> str:
    scratch = workdir / "scratch"
    scratch.mkdir(parents=True, exist_ok=True)
    (scratch / "tmp").mkdir(exist_ok=True)
    server.requests = []
    server.served = 0
    server.script = script
    server.tag = tag
    command = [
        pi, "--provider", PROVIDER, "--model", "scripted", "--offline", "--no-extensions",
        "--no-mcp", "--no-skills", "--no-prompt-templates", "--no-themes", "--no-context-files", "--mode", "json", "-p", "run the scripted calls",
    ]
    for path in extensions:
        command += ["-e", str(path)]
    if session is not None:
        command += ["--session", str(session)]
    env = {key: value for key, value in os.environ.items() if not key.startswith("A2A_")}
    result = subprocess.run(
        command,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        cwd=scratch,
        timeout=120,
        env={**env, "HOME": str(workdir / "home"), "PI_CODING_AGENT_DIR": str(workdir / "agent"), "TMPDIR": str(scratch / "tmp")},
    )
    if result.returncode != 0:
        raise RuntimeError(f"pi 退出码 {result.returncode}: {result.stderr[-600:]}")
    return result.stderr


def request_text(server: ThreadingHTTPServer, at: int) -> list[dict]:
    return json.loads(server.requests[at])["messages"]


def flat_text(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    return "".join(part.get("text", "") for part in content or [] if isinstance(part, dict))


def total_text(messages: list[dict]) -> int:
    return sum(len(flat_text(message)) for message in messages)


def pairing(messages: list[dict]) -> list[str]:
    calls: dict = {}
    results: set = set()
    for message in messages:
        if message.get("role") == "assistant":
            for item in message.get("tool_calls") or []:
                calls[item["id"]] = item["function"]["name"]
        elif message.get("role") == "tool":
            results.add(message.get("tool_call_id"))
    problems = []
    if results - set(calls):
        problems.append(f"模型视图里有结果没有对应调用:{sorted(results - set(calls))}")
    if set(calls) - results:
        problems.append(f"模型视图里有调用没有结果:{sorted(set(calls) - results)}")
    return problems


def entries_of(session: Path) -> list[dict]:
    return [json.loads(line) for line in session.read_text().splitlines()]


def edits_of(entries: list[dict]) -> list[dict]:
    return [entry for entry in entries if entry["type"] == "context_edit"]


def evaluations_of(entries: list[dict]) -> list[dict]:
    return [entry for entry in entries if entry["type"] == "custom" and entry.get("customType") == "task-prune"]


def retentions_of(entries: list[dict]) -> list[dict]:
    return [entry for entry in entries if entry["type"] == "custom_message" and entry.get("customType") == "task-prune.retention"]


def entry_ids_for_calls(entries: list[dict], call_ids: set[str]) -> set[str]:
    ids = set()
    for entry in entries:
        if entry["type"] != "message":
            continue
        message = entry["message"]
        if message["role"] == "assistant" and any(item.get("id") in call_ids for item in message["content"] if item.get("type") == "toolCall"):
            ids.add(entry["id"])
        elif message["role"] == "toolResult" and message["toolCallId"] in call_ids:
            ids.add(entry["id"])
    return ids


def lint(pi: str, package_root: Path) -> list[str]:
    problems = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), ScriptedModel)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory(prefix="task-prune-") as tmp:
            workdir = Path(tmp)
            home = workdir / "home"
            agent_dir = workdir / "agent"
            ext_dir = workdir / "ext"
            for path in (home, agent_dir, ext_dir / "node_modules"):
                path.mkdir(parents=True)
            (ext_dir / "blob.ts").write_text(STUB_TOOL.replace("@SIZE@", str(BLOB_SIZE)))
            for name in ("todo.ts", "task-prune.ts"):
                shutil.copyfile(ROOT / "extensions" / name, ext_dir / name)
            os.symlink(package_root / "node_modules" / "typebox", ext_dir / "node_modules" / "typebox")
            (agent_dir / "models.json").write_text(
                json.dumps({"providers": {PROVIDER: {"baseUrl": f"http://127.0.0.1:{server.server_address[1]}/v1", "api": "openai-completions", "apiKey": "scripted", "models": [{"id": "scripted"}]}}})
            )
            extensions = [ext_dir / "blob.ts", ext_dir / "todo.ts", ext_dir / "task-prune.ts"]
            stderr = run_session(pi, server, workdir, "a", RUN_A, extensions)
            if re.search(r"(extension|task-prune|todo|blob)[^\n]*(error|failed)", stderr, re.IGNORECASE):
                problems.append(f"第一段(任务 #1 完成、#2 开工)扩展报错: {stderr.strip()[-400:]}")
            sessions = sorted((agent_dir / "sessions").rglob("*.jsonl"))
            if len(sessions) != 1:
                return problems + [f"第一段应恰好留下 1 个会话文件,实际 {len(sessions)} 个"]
            session = sessions[0]
            first = entries_of(session)
            pruned = entry_ids_for_calls(first, {"a_2_0", "a_3_0", "a_4_0"})
            first_edits = edits_of(first)
            if len(first_edits) != 6 or any(edit["replacement"] is not None for edit in first_edits):
                problems.append(f"第一段应落 6 条省略编辑(调用与结果成对),实际 {[(edit['targetId'], edit['replacement']) for edit in first_edits]}")
            if {edit["targetId"] for edit in first_edits} != pruned:
                problems.append(f"省略编辑的目标不是任务 #1 的三条调用及其结果: {sorted({edit['targetId'] for edit in first_edits} ^ pruned)}")
            evaluations = evaluations_of(first)
            if len(evaluations) != 1 or [(item["id"], item["verdict"]) for item in evaluations[0]["data"]["verdicts"]] != [(1, "pruned")] or evaluations[0]["data"]["trigger"] != "in_progress" or evaluations[0]["data"]["verdicts"][0]["netTokens"] < 30000:
                problems.append(f"第一段应恰有一条评估记录且 #1 已剪: {[entry['data'] for entry in evaluations]}")
            retentions = retentions_of(first)
            if len(retentions) != 1:
                problems.append(f"第一段应恰有一条保留消息,实际 {len(retentions)} 条")
            else:
                content = retentions[0]["content"]
                for needle in (RETENTION_HEAD, "已完成任务 #1 — 摸清调用链", "完成描述:调用链是 A→B→C,入口在 src/b.ts", f"完成调用 a_4_0"):
                    if needle not in content:
                        problems.append(f"保留消息缺 {needle!r}: {content[:400]}")
                details = retentions[0]["details"]
                if (details.get("kind"), [task["id"] for task in details.get("tasks", [])], sorted(details.get("omitted", [])), details.get("replaced")) != ("committed", [1], sorted(pruned), []):
                    problems.append(f"保留消息的 committed 记录不对: {details}")
                start_entry = next((entry for entry in first if entry["id"] == details["tasks"][0]["startId"]), None)
                end_entry = next((entry for entry in first if entry["id"] == details["tasks"][0]["endId"]), None)
                if not start_entry or not end_entry or start_entry["message"]["role"] != "assistant" or start_entry["message"]["content"][0]["id"] != "a_2_0" or end_entry["message"]["toolCallId"] != "a_4_0":
                    problems.append(f"原始区间应从 in_progress 调用的消息到 done 的结果: {details['tasks'][0]}")
            if first_edits and evaluations and retentions and first.index(first_edits[-1]) >= first.index(evaluations[0]) or (evaluations and retentions and first.index(evaluations[0]) >= first.index(retentions[0])):
                problems.append("草稿顺序不对:省略编辑、评估记录、保留消息应依次落盘")
            if any(entry["type"] == "message" and entry["message"]["role"] == "user" and entry["id"] in {edit["targetId"] for edit in first_edits} for entry in first):
                problems.append("用户消息被剪了")

            stderr = run_session(pi, server, workdir, "b", RUN_B, extensions, session)
            if re.search(r"(extension|task-prune|todo|blob)[^\n]*(error|failed)", stderr, re.IGNORECASE):
                problems.append(f"续接会话时扩展报错: {stderr.strip()[-400:]}")
            reloaded = request_text(server, 0)
            problems += pairing(reloaded)
            if any("BLOB_A" in flat_text(message) for message in reloaded):
                problems.append("续接会话后的第一次模型请求里,已剪的大结果还在")
            if not any(RETENTION_HEAD in flat_text(message) and message["role"] == "user" for message in reloaded):
                problems.append("续接会话后的第一次模型请求里没有保留消息(user 角色)")
            if not any(item["id"] == "a_5_0" for message in reloaded if message["role"] == "assistant" for item in message.get("tool_calls") or []):
                problems.append("续接会话后的第一次模型请求里,任务 #2 的开工调用被剪了")
            second = entries_of(session)
            second_edits = edits_of(second)
            fresh_edits = [edit for edit in second_edits if edit not in first_edits]
            pruned_two = entry_ids_for_calls(second, {"a_5_0", "b_1_0"})
            blob_b = next((entry["id"] for entry in second if entry["type"] == "message" and entry["message"]["role"] == "toolResult" and entry["message"]["toolCallId"] == "b_0_1"), None)
            written = entry_ids_for_calls(second, {"b_0_0"})
            expected_null = pruned_two | ({retentions[0]["id"]} if retentions else set())
            if sorted(edit["targetId"] for edit in fresh_edits if edit["replacement"] is None) != sorted(expected_null):
                problems.append(f"第二段的省略编辑应是 #2 的两条调用及结果加上旧保留消息: {[(edit['targetId'], edit['replacement']) for edit in fresh_edits]}")
            replaced = [edit for edit in fresh_edits if edit["replacement"] is not None]
            if len(replaced) != 1 or replaced[0]["targetId"] != blob_b or PLACEHOLDER_HEAD not in replaced[0]["replacement"]["content"][0]["text"]:
                problems.append(f"第二段应恰有一条把大结果置换成占位的编辑(产物型 write 所在消息保留): {replaced}")
            if written & {edit["targetId"] for edit in second_edits}:
                problems.append("产物型调用(write)或其结果被编辑了")
            evaluations = evaluations_of(second)
            if len(evaluations) != 2 or [(item["id"], item["verdict"]) for item in evaluations[1]["data"]["verdicts"]] != [(2, "pruned")] or evaluations[1]["data"]["trigger"] != "add":
                problems.append(f"第二段应新增一条评估记录且 #2 已剪(add 触发): {[entry['data'] for entry in evaluations[1:]]}")
            retentions = retentions_of(second)
            if len(retentions) != 2:
                problems.append(f"第二段应新增一条保留消息,实际共 {len(retentions)} 条")
            else:
                content = retentions[1]["content"]
                for needle in (RETENTION_HEAD, "已完成任务 #1 — 摸清调用链", "已完成任务 #2 — 写 src/a.ts", "完成描述:src/a.ts 已写入 2 行", "变更清单:", "src/a.ts  +2(第 1 版)"):
                    if needle not in content:
                        problems.append(f"滚动后的保留消息缺 {needle!r}: {content[:600]}")
                details = retentions[1]["details"]
                if (details.get("chains"), [task["id"] for task in details.get("tasks", [])], sorted(details.get("omitted", [])), details.get("replaced")) != (1, [2], sorted(pruned_two), [blob_b]):
                    problems.append(f"滚动后的 committed 记录不对(只记本次剪的任务,历史在正文里): {details}")
            if (workdir / "scratch" / "src" / "a.ts").read_text() != "a\nb\n":
                problems.append("write 工具没有真的落盘")

            stderr = run_session(pi, server, workdir, "c", RUN_C, extensions, session)
            if re.search(r"(extension|task-prune|todo|blob)[^\n]*(error|failed)", stderr, re.IGNORECASE):
                problems.append(f"再次续接会话时扩展报错: {stderr.strip()[-400:]}")
            final = request_text(server, 0)
            problems += pairing(final)
            texts = [flat_text(message) for message in final]
            if sum(RETENTION_HEAD in text for text in texts) != 1:
                problems.append("最终视图里保留消息应恰有一条(旧的已滚动掉)")
            if sum(PLACEHOLDER_HEAD in text for text in texts) != 1:
                problems.append("最终视图里占位应恰有一条")
            if any("BLOB_A" in text or "BLOB_B" in text for text in texts):
                problems.append("最终视图里大结果还在")
            if not any("已完成任务 #2 — 写 src/a.ts" in text for text in texts) or not any("已完成任务 #1 — 摸清调用链" in text for text in texts):
                problems.append("最终视图里两个已完成任务的保留段不全")
            if not any(message["role"] == "tool" and "a.ts" in flat_text(message) for message in final):
                problems.append("最终视图里 write 的结果不见了")
            if not any(item["id"] == "b_2_0" for message in final if message["role"] == "assistant" for item in message.get("tool_calls") or []):
                problems.append("最终视图里任务 #3 的登记调用被剪了")
            if total_text(final) >= 5000:
                problems.append(f"最终视图仍然很大({total_text(final)} 字符)——两次剪裁都没在模型视图里生效")
    finally:
        server.shutdown()
        server.server_close()
    return problems


if __name__ == "__main__":
    pi = pi_binary()
    if pi is None:
        print("task_prune_real_session: skip(默认路径下无 pi)")
        sys.exit(0)
    package_root = pi_package_root(pi)
    if package_root is None:
        print("task_prune_real_session: skip(找不到 pi 包根目录,typebox 无法解析)")
        sys.exit(0)
    try:
        found = lint(pi, package_root)
    except (RuntimeError, json.JSONDecodeError, KeyError, IndexError, OSError, StopIteration, subprocess.TimeoutExpired) as error:
        print(f"task_prune_real_session: E2E 执行失败: {error!r}")
        sys.exit(1)
    for item in found:
        print(f"task_prune_real_session: {item}")
    print("task_prune_real_session: ok" if not found else "")
    sys.exit(1 if found else 0)
