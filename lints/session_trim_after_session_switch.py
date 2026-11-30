#!/usr/bin/env python3
import hashlib
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "session_trim_after_session_switch"
PROVIDER = "trimprobe"
ITEM = "裁剪窗口之前加的待办"
TRIMMED = "会话历史已裁剪"
NAMES = ["session-trim.ts", "todo.ts"]
SMALL = {"compactions": 4, "per": 40, "pad": 50}
COUNTS = ("userMessages", "assistantMessages", "toolCalls", "toolResults", "totalMessages")


def helper(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "lints" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class ScriptedModel(BaseHTTPRequestHandler):
    script: deque = deque()

    def log_message(self, *args):
        pass

    def reply(self, body: bytes, kind: str):
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        self.reply(json.dumps({"object": "list", "data": [{"id": "scripted", "object": "model"}]}).encode(), "application/json")

    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        step = self.script.popleft() if self.script else ("text", "空闲")
        if step[0] == "tool":
            deltas, finish = [{"tool_calls": [{"index": 0, "id": "call_list", "type": "function", "function": {"name": step[1], "arguments": json.dumps(step[2])}}]}], "tool_calls"
        else:
            deltas, finish = [{"role": "assistant", "content": step[1]}], "stop"
        chunks = [{"choices": [{"index": 0, "delta": delta, "finish_reason": None}]} for delta in deltas]
        chunks.append({"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]})
        self.reply(("".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n").encode(), "text/event-stream")


class Rpc:
    def __init__(self, e2e, work: Path, port: int, cwd: Path, settings: dict):
        flags, env = e2e.prepare(work, e2e.pi_package_root(e2e.pi_binary()), port, NAMES, cwd)
        (work / "agent" / "settings.json").write_text(json.dumps({"quietStartup": True, **settings}))
        self.lines: list[str] = []
        self.errors: list[str] = []
        self.proc = subprocess.Popen(
            [e2e.pi_binary(), "--provider", PROVIDER, "--model", "scripted", "--offline", *flags, "--mode", "rpc"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=cwd,
            env={**os.environ, **env},
        )
        for stream, sink in ((self.proc.stdout, self.lines), (self.proc.stderr, self.errors)):
            threading.Thread(target=self.pump, args=(stream, sink), daemon=True).start()
        time.sleep(2.5)

    @staticmethod
    def pump(stream, sink: list[str]):
        for line in stream:
            sink.append(line.rstrip("\n"))

    def call(self, ident: str, command: dict, settle: float) -> dict | None:
        self.proc.stdin.write(json.dumps({"id": ident, **command}) + "\n")
        self.proc.stdin.flush()
        deadline = time.time() + 120
        while time.time() < deadline and self.proc.poll() is None:
            for line in self.lines:
                try:
                    item = json.loads(line)
                except ValueError:
                    continue
                if item.get("id") == ident and item.get("type") == "response":
                    time.sleep(settle)
                    return item
            time.sleep(0.1)
        time.sleep(settle)
        return None

    def counted(self, needle: str) -> int:
        return sum(needle in line for line in self.lines)

    def tool_text(self, tool: str) -> str | None:
        for line in self.lines:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if item.get("type") == "tool_execution_end" and item.get("toolName") == tool:
                content = (item.get("result") or {}).get("content") or []
                return content[0].get("text") if content else None
        return None

    def close(self):
        self.proc.kill()
        self.proc.wait()


def totals(data: bytes) -> dict:
    counts = dict.fromkeys(COUNTS, 0)
    tokens = {"input": 0, "output": 0, "cacheRead": 0, "cacheWrite": 0}
    cost = 0.0
    for line in data.split(b"\n"):
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if entry.get("type") in ("usage", "compaction", "branch_summary") and entry.get("usage"):
            tokens = {key: tokens[key] + entry["usage"].get(key, 0) for key in tokens}
            cost += (entry["usage"].get("cost") or {}).get("total", 0)
        if entry.get("type") != "message":
            continue
        message = entry.get("message") or {}
        counts["totalMessages"] += 1
        if message.get("role") == "user":
            counts["userMessages"] += 1
        elif message.get("role") == "toolResult":
            counts["toolResults"] += 1
            if message.get("usage"):
                tokens = {key: tokens[key] + message["usage"].get(key, 0) for key in tokens}
                cost += (message["usage"].get("cost") or {}).get("total", 0)
        elif message.get("role") == "assistant":
            counts["assistantMessages"] += 1
            content = message.get("content")
            counts["toolCalls"] += sum(1 for block in (content if isinstance(content, list) else []) if isinstance(block, dict) and block.get("type") == "toolCall")
            if message.get("usage"):
                tokens = {key: tokens[key] + message["usage"].get(key, 0) for key in tokens}
                cost += (message["usage"].get("cost") or {}).get("total", 0)
    return {**counts, "tokens": {**tokens, "total": sum(tokens.values())}, "cost": cost}


def same_stats(stats: dict | None, want: dict) -> list[str]:
    if not stats or not stats.get("success"):
        return [f"get_session_stats 没成功: {stats}"]
    got = stats["data"]
    problems = [f"裁剪后 get_session_stats 的 {key} 只剩窗口: 应为 {want[key]},实得 {got.get(key)}" for key in COUNTS if got.get(key) != want[key]]
    if (got.get("tokens") or {}).get("total") != want["tokens"]["total"] or any((got.get("tokens") or {}).get(key) != want["tokens"][key] for key in ("input", "output", "cacheRead", "cacheWrite")):
        problems.append(f"裁剪后 get_session_stats 的 token 累计只剩窗口: 应为 {want['tokens']},实得 {got.get('tokens')}")
    if abs((got.get("cost") or 0) - want["cost"]) > 1e-6:
        problems.append(f"裁剪后 get_session_stats 的花费只剩窗口: 应为 {want['cost']},实得 {got.get('cost')}")
    return problems


def lint() -> list[str]:
    e2e = helper("session_trim_real_session")
    builder = helper("session_trim_keeps_context")
    server = ThreadingHTTPServer(("127.0.0.1", 0), ScriptedModel)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    try:
        with tempfile.TemporaryDirectory(prefix="kit-trim-switch-") as tmp:
            work = Path(tmp)
            cwd = work / "cwd"
            cwd.mkdir(parents=True)
            made = builder.drive("fixture", {**SMALL, "cwd": str(cwd), "sessionDir": str(work / "fixture" / "sessions"), "provider": PROVIDER, "model": "scripted"})["fixture"]
            session = Path(made["file"])
            size = session.stat().st_size
            with session.open("rb") as handle:
                head = hashlib.sha256(handle.read(size)).hexdigest()
            ScriptedModel.script = deque([("text", "先起个头")])
            rpc = Rpc(e2e, work / "run", port, cwd, {"sessionTrim": {"minEntries": 10}, "compaction": {"keepRecentTokens": 50}})
            try:
                first = rpc.call("1", {"type": "prompt", "message": "开始"}, 2)
                ScriptedModel.script = deque([("tool", "todo", {"action": "list"}), ("text", "好了")])
                switched = rpc.call("2", {"type": "switch_session", "sessionPath": str(session)}, 4)
                rpc.call("3", {"type": "prompt", "message": "看看清单"}, 3)
                listed = rpc.tool_text("todo")
                stats = rpc.call("4", {"type": "get_session_stats"}, 0)
                want = totals(session.read_bytes())
                entries = rpc.call("5", {"type": "get_entries"}, 1)
                made["rows"] = sum(1 for line in session.read_bytes().split(b"\n") if line.strip()) - 1
                trimmed_before = rpc.counted(TRIMMED)
                ScriptedModel.script = deque([("text", "压缩之后的摘要")])
                compacted = rpc.call("6", {"type": "compact"}, 4)
                stats_after = rpc.call("7", {"type": "get_session_stats"}, 0)
                want_after = totals(session.read_bytes())
                alive = rpc.proc.poll() is None
                trimmed, errors = rpc.counted(TRIMMED), rpc.errors[-5:]
            finally:
                rpc.close()
            with session.open("rb") as handle:
                grown = handle.read()
    finally:
        server.shutdown()
        server.server_close()
    problems = []
    if not first or not first.get("success") or not switched or not switched.get("success"):
        problems.append(f"RPC 的首次提问或换会话没成功: first={first} switched={switched}")
    if not alive:
        problems.append(f"换到大会话后 pi 进程没了: {errors}")
    if trimmed_before == 0:
        problems.append(f"换到大会话后应出现「{TRIMMED}」: {trimmed_before} 条")
    if ITEM not in (listed or ""):
        problems.append(f"换会话并裁剪后 todo 清单丢了窗口之前加的条目: {listed!r}")
    tail = grown[size:]
    if hashlib.sha256(grown[:size]).hexdigest() != head or not tail.strip():
        problems.append("会话文件里原有的内容被动了,或换会话之后没有追加任何内容")
    problems += same_stats(stats, want)
    got = (entries or {}).get("data") or {}
    rows = got.get("entries") or []
    early = [entry for entry in rows if entry.get("type") == "message" and (entry.get("message") or {}).get("role") == "user" and "开始" in json.dumps((entry.get("message") or {}).get("content"), ensure_ascii=False)]
    if not early or len(rows) != made["rows"]:
        problems.append(f"裁剪后 get_entries 里窗口之前的条目应原样读回(第一条提问「开始」在,条数与文件一致): 早条目 {len(early)} 条,共 {len(rows)} 条,文件里 {made['rows']} 条")
    if not compacted or not compacted.get("success"):
        problems.append(f"RPC 的 compact 没成功: {compacted}")
    if trimmed <= trimmed_before:
        problems.append(f"压缩之后应再裁一次(「{TRIMMED}」从 {trimmed_before} 条变多): {trimmed} 条")
    problems += same_stats(stats_after, want_after)
    return problems


if __name__ == "__main__":
    e2e = helper("session_trim_real_session")
    if e2e.pi_binary() is None or e2e.pi_package_root(e2e.pi_binary()) is None:
        print(f"{NAME}: skip(无已安装的 pi)")
        sys.exit(0)
    try:
        found = lint()
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError, KeyError, TypeError, LookupError, RuntimeError) as error:
        print(f"{NAME}: E2E 执行失败: {error}")
        sys.exit(1)
    for item in found:
        print(f"{NAME}: {item}")
    print(f"{NAME}: ok(真实 pi 换到大会话后照样裁剪:todo 清单完整,get_session_stats 仍是全会话累计,get_entries 能原样读回窗口之前的条目,/compact 之后再裁一次)" if not found else "")
    sys.exit(1 if found else 0)
