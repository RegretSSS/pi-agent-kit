#!/usr/bin/env python3
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "session_trim_real_session"
PROVIDER = "trimprobe"
DONE = "TRIM_PROBE_DONE"
ITEM = "裁剪窗口之前加的待办"
RSS = "awk '/VmRSS/{print $2}' /proc/$PPID/status"
FIXTURE = {"compactions": 8, "per": 600, "pad": 30000}


def pi_binary() -> str | None:
    found = shutil.which("pi")
    if found:
        return found
    fallback = Path.home() / ".local" / "bin" / "pi"
    return str(fallback) if fallback.exists() else None


def pi_package_root(pi: str) -> Path | None:
    for parent in Path(pi).resolve().parents:
        if (parent / "node_modules" / "typebox" / "package.json").exists():
            return parent
    return None


class ScriptedModel(BaseHTTPRequestHandler):
    seen: list[str] = []
    shell = RSS
    tag = ""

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
        request = json.loads(raw or b"{}")
        wanted = (f"call_rss_{self.tag}", f"call_todo_{self.tag}")
        tools = [message for message in request.get("messages") or [] if message.get("role") == "tool" and message.get("tool_call_id") in wanted]
        for message in tools[len(self.seen):]:
            self.seen.append((message.get("tool_call_id"), str(message.get("content") or "")))
        time.sleep(0.2)
        if len(tools) == 0:
            deltas, finish = [{"tool_calls": [{"index": 0, "id": f"call_rss_{self.tag}", "type": "function", "function": {"name": "bash", "arguments": json.dumps({"command": self.shell})}}]}], "tool_calls"
        elif len(tools) == 1:
            deltas, finish = [{"tool_calls": [{"index": 0, "id": f"call_todo_{self.tag}", "type": "function", "function": {"name": "todo", "arguments": json.dumps({"action": "list"})}}]}], "tool_calls"
        else:
            deltas, finish = [{"role": "assistant", "content": DONE}], "stop"
        chunks = [{"choices": [{"index": 0, "delta": delta, "finish_reason": None}]} for delta in deltas]
        chunks.append({"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]})
        body = ("".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def prepare(work: Path, package_root: Path, port: int, names: list[str], cwd: Path) -> tuple[list[str], dict]:
    home, agent, ext = (work / name for name in ("home", "agent", "ext"))
    for path in (home, agent, ext / "node_modules", cwd, work / "tmp"):
        path.mkdir(parents=True, exist_ok=True)
    os.symlink(package_root / "node_modules" / "typebox", ext / "node_modules" / "typebox")
    os.symlink(package_root / "node_modules" / "@earendil-works", ext / "node_modules" / "@earendil-works")
    for name in names:
        shutil.copyfile(ROOT / "extensions" / name, ext / name)
    (agent / "models.json").write_text(json.dumps({"providers": {PROVIDER: {"baseUrl": f"http://127.0.0.1:{port}/v1", "api": "openai-completions", "apiKey": "scripted", "models": [{"id": "scripted"}]}}}))
    (agent / "settings.json").write_text(json.dumps({"quietStartup": True}))
    flags = ["--no-extensions", *[part for name in names for part in ("-e", str(ext / name))], "--no-mcp", "--no-skills", "--no-prompt-templates", "--no-themes", "--no-context-files"]
    env = {"HOME": str(home), "PI_CODING_AGENT_DIR": str(agent), "TMPDIR": str(work / "tmp"), "TERM": "xterm-256color"}
    return flags, env


def probe(pi: str, work: Path, package_root: Path, port: int, names: list[str], session: Path, command: str, cwd: Path) -> dict:
    flags, env = prepare(work, package_root, port, names, cwd)
    ScriptedModel.seen = []
    ScriptedModel.shell = command
    ScriptedModel.tag = work.name
    size = session.stat().st_size
    with session.open("rb") as handle:
        before = hashlib.sha256(handle.read(size)).hexdigest()
    result = subprocess.run(
        [pi, "--provider", PROVIDER, "--model", "scripted", "--offline", *flags, "--session", str(session), "-p", "接着做"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        cwd=cwd,
        env={**os.environ, **env},
        timeout=240,
    )
    with session.open("rb") as handle:
        after = hashlib.sha256(handle.read(size)).hexdigest()
    rss = [int(digits.group()) for call, text in ScriptedModel.seen if call == f"call_rss_{ScriptedModel.tag}" and (digits := re.search(r"\d+", text))]
    todos = [text for call, text in ScriptedModel.seen if call == f"call_todo_{ScriptedModel.tag}" and ITEM in text]
    return {
        "exit": result.returncode,
        "done": DONE in result.stdout,
        "errors": result.stderr[-600:],
        "rss": int(rss[0]) if rss else None,
        "todo": todos[0][:120] if todos else None,
        "grew": session.stat().st_size - size,
        "intact": after.startswith(before),
    }


def fixture(work: Path, cwd: Path) -> Path:
    from importlib.util import module_from_spec, spec_from_file_location

    spec = spec_from_file_location("driver", ROOT / "lints" / "session_trim_keeps_context.py")
    helper = module_from_spec(spec)
    spec.loader.exec_module(helper)
    made = helper.drive("fixture", {**FIXTURE, "cwd": str(cwd), "sessionDir": str(work / "fixture" / "sessions"), "provider": PROVIDER, "model": "scripted"})["fixture"]
    return Path(made["file"])


def lint(pi: str, package_root: Path) -> list[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), ScriptedModel)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    port = server.server_address[1]
    try:
        with tempfile.TemporaryDirectory(prefix="kit-session-trim-e2e-") as tmp:
            work = Path(tmp)
            cwd = work / "cwd"
            session = fixture(work, cwd)
            size = session.stat().st_size
            settle = f"sleep 20; {RSS}"
            control = probe(pi, work / "control", package_root, port, ["todo.ts"], session, settle, cwd)
            trimmed = probe(pi, work / "trimmed", package_root, port, ["session-trim.ts", "todo.ts"], session, settle, cwd)
    finally:
        server.shutdown()
        server.server_close()
    problems = []
    for label, run in (("不带裁剪", control), ("带裁剪", trimmed)):
        if run["exit"] != 0 or not run["done"]:
            problems.append(f"{label}的那次运行没有跑完: exit {run['exit']},stderr 末尾: {run['errors']!r}")
        if ITEM not in (run["todo"] or ""):
            problems.append(f"{label}的那次运行里 todo 清单丢了窗口之前加的条目: {run['todo']!r}")
        if not run["intact"] or run["grew"] <= 0:
            problems.append(f"{label}的那次运行动了会话文件里原有的内容: 原有 {size} 字节的哈希变了,或没有追加")
        if run["rss"] is None:
            problems.append(f"{label}的那次运行没量到 pi 进程的常驻内存: {run['errors']!r}")
    if control["rss"] and trimmed["rss"] and trimmed["rss"] > control["rss"] * 0.6:
        problems.append(f"裁剪后 pi 进程的常驻内存应明显低于不裁剪: 不裁 {control['rss']} kB,裁剪 {trimmed['rss']} kB")
    return problems


if __name__ == "__main__":
    pi = pi_binary()
    if pi is None or pi_package_root(pi) is None:
        print(f"{NAME}: skip(无已安装的 pi)")
        sys.exit(0)
    try:
        found = lint(pi, pi_package_root(pi))
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError, KeyError, TypeError, LookupError, RuntimeError) as error:
        print(f"{NAME}: E2E 执行失败: {error}")
        sys.exit(1)
    for item in found:
        print(f"{NAME}: {item}")
    print(f"{NAME}: ok(真实 pi 打开 8 次压缩的大会话:裁剪后进程常驻内存明显下降,模型照常对话、todo 状态还在,会话文件只追加)" if not found else "")
    sys.exit(1 if found else 0)
