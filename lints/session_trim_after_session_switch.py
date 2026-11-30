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
REFUSED = "会话没裁"
NAMES = ["session-trim.ts", "todo.ts"]
SMALL = {"compactions": 4, "per": 40, "pad": 50}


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

    def todo_list(self) -> str | None:
        for line in self.lines:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if item.get("type") == "tool_execution_end" and item.get("toolName") == "todo":
                content = (item.get("result") or {}).get("content") or []
                return content[0].get("text") if content else None
        return None

    def close(self):
        self.proc.kill()
        self.proc.wait()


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
            rpc = Rpc(e2e, work / "run", port, cwd, {"sessionTrim": {"minEntries": 10}})
            try:
                first = rpc.call("1", {"type": "prompt", "message": "开始"}, 2)
                ScriptedModel.script = deque([("tool", "todo", {"action": "list"}), ("text", "好了")])
                switched = rpc.call("2", {"type": "switch_session", "sessionPath": str(session)}, 4)
                rpc.call("3", {"type": "prompt", "message": "看看清单"}, 3)
                alive = rpc.proc.poll() is None
                trimmed, refused, listed = rpc.counted(TRIMMED), rpc.counted(REFUSED), rpc.todo_list()
                errors = rpc.errors[-5:]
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
    if trimmed == 0 or refused:
        problems.append(f"换到大会话(旧扩展实例已作废)后应照样裁剪且不该有「{REFUSED}」: 裁剪提示 {trimmed} 条, 拒裁提示 {refused} 条")
    if ITEM not in (listed or ""):
        problems.append(f"换会话并裁剪后 todo 清单丢了窗口之前加的条目: {listed!r}")
    tail = grown[size:]
    snapshots = tail.count(b'"todo-state"')
    if hashlib.sha256(grown[:size]).hexdigest() != head or tail.count(b"\n") <= snapshots:
        problems.append("会话文件里原有的内容被动了,或换会话之后没有追加任何内容")
    if snapshots != 1:
        problems.append(f"换会话后的那次裁剪应让在岗的 todo 检查点恰好落一份快照: 追加了 {snapshots} 份")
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
    print(f"{NAME}: ok(真实 pi 换到大会话后照样裁剪:旧扩展实例已作废也不拦裁剪,todo 清单完整,只追加一份快照)" if not found else "")
    sys.exit(1 if found else 0)
