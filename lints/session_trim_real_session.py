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
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "session_trim_real_session"
PROVIDER = "trimprobe"
DONE = "TRIM_PROBE_DONE"
ITEM = "裁剪窗口之前加的待办"
RSS = "awk '/VmRSS/{print $2}' /proc/$PPID/status"
FIXTURE = {"compactions": 8, "per": 600, "pad": 30000}
STORM = """import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

export default async function (pi: ExtensionAPI) {
	const { Type } = await import("typebox");
	pi.registerTool({
		name: "storm",
		label: "Storm",
		description: "把会话里的每一条都读一遍",
		parameters: Type.Object({}),
		async execute(_id, _params, _signal, _onUpdate, ctx) {
			let bytes = 0;
			for (const entry of ctx.sessionManager.getEntries()) bytes += JSON.stringify(entry).length;
			return { content: [{ type: "text", text: String(bytes) }], details: {} };
		},
	});
}
"""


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
    steps: deque = deque()
    seen: list[tuple[str, str]] = []
    tag = ""
    calls = 0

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
        tools = [message for message in request.get("messages") or [] if message.get("role") == "tool"]
        for message in tools[len(self.seen):]:
            self.seen.append((message.get("tool_call_id"), str(message.get("content") or "")))
        time.sleep(0.2)
        step = self.steps.popleft() if self.steps else ("text", DONE)
        if step[0] in ("bash", "todo", "storm"):
            ScriptedModel.calls += 1
            arguments = {"command": step[1]} if step[0] == "bash" else (step[1] if step[0] == "todo" else {})
            deltas, finish = [{"tool_calls": [{"index": 0, "id": f"call_{ScriptedModel.tag}_{ScriptedModel.calls}", "type": "function", "function": {"name": step[0], "arguments": json.dumps(arguments)}}]}], "tool_calls"
        else:
            deltas, finish = [{"role": "assistant", "content": step[1]}], "stop"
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


def probe(pi: str, work: Path, package_root: Path, port: int, names: list[str], session: Path, steps: list[tuple], cwd: Path, storm: bool = False) -> dict:
    flags, env = prepare(work, package_root, port, names, cwd)
    if storm:
        (work / "ext" / "storm.ts").write_text(STORM)
        at = flags.index("--no-mcp")
        flags[at:at] = ["-e", str(work / "ext" / "storm.ts")]
    ScriptedModel.seen = []
    ScriptedModel.steps = deque(steps)
    ScriptedModel.calls = 0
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
        timeout=400,
    )
    with session.open("rb") as handle:
        after = hashlib.sha256(handle.read(size)).hexdigest()
    replies = dict(ScriptedModel.seen)
    results = [replies.get(f"call_{ScriptedModel.tag}_{number}") for number in range(1, len(steps) + 1)]
    return {
        "exit": result.returncode,
        "done": DONE in result.stdout,
        "errors": result.stderr[-600:],
        "results": results,
        "grew": session.stat().st_size - size,
        "intact": after.startswith(before),
    }


def number(text: str | None) -> int | None:
    found = re.fullmatch(r"\s*(\d+)\s*", text or "")
    return int(found.group(1)) if found else None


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
            control = probe(pi, work / "control", package_root, port, ["todo.ts"], session, [("bash", settle), ("todo", {"action": "list"})], cwd)
            trimmed = probe(
                pi,
                work / "trimmed",
                package_root,
                port,
                ["session-trim.ts", "todo.ts"],
                session,
                [("bash", settle), ("todo", {"action": "list"}), ("storm", None), ("bash", RSS), ("bash", f"sleep 25; {RSS}")],
                cwd,
                storm=True,
            )
    finally:
        server.shutdown()
        server.server_close()
    problems = []
    for label, run in (("不带裁剪", control), ("带裁剪", trimmed)):
        if run["exit"] != 0 or not run["done"]:
            problems.append(f"{label}的那次运行没有跑完: exit {run['exit']},stderr 末尾: {run['errors']!r}")
        if ITEM not in (run["results"][1] or ""):
            problems.append(f"{label}的那次运行里 todo 清单丢了窗口之前加的条目: {run['results'][1]!r}")
        if not run["intact"] or run["grew"] <= 0:
            problems.append(f"{label}的那次运行动了会话文件里原有的内容: 原有 {size} 字节的哈希变了,或没有追加")
    bare, cold, touched, settled = number(control["results"][0]), number(trimmed["results"][0]), number(trimmed["results"][3]), number(trimmed["results"][4])
    storm = number(trimmed["results"][2])
    if None in (bare, cold, touched, settled, storm):
        problems.append(f"没量到 pi 进程的常驻内存或读回的字节数: 不裁 {control['results']},裁剪 {trimmed['results']}")
    else:
        if cold > bare * 0.6:
            problems.append(f"裁剪后 pi 进程的常驻内存应明显低于不裁剪: 不裁 {bare} kB,裁剪 {cold} kB")
        if touched <= cold * 1.2:
            problems.append(f"整份读一遍后常驻内存应明显涨上去(冷条目真的被读回了): 读前 {cold} kB,读后 {touched} kB")
        if storm < size * 0.8:
            problems.append(f"整份读一遍应读回接近整份会话的字节: 读回 {storm},文件 {size}")
        if settled > touched * 0.8 or settled > cold * 1.25:
            problems.append(f"读回之后应自动重裁、常驻内存回落: 读前 {cold} kB,读后 {touched} kB,静置后 {settled} kB")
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
    print(f"{NAME}: ok(真实 pi 打开 8 次压缩的大会话:裁剪后进程常驻内存明显下降,模型照常对话、todo 状态还在,会话文件只追加;整份读一遍时冷条目被读回、内存涨上去,静置后自动重裁回落)" if not found else "")
    sys.exit(1 if found else 0)
