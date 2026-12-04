#!/usr/bin/env python3
import fcntl
import json
import os
import pty
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "quiet_tui_fullscreen_session"
PROVIDER = "quiettuifull"
COMMANDS = ["printf 'OUT_ONE\\n'; exit 0", "printf 'OUT_TWO\\n'; exit 3", "printf 'OUT_THREE\\n'; exit 0"]
FINAL = "QUIET_TUI_FULLSCREEN_DONE"
SPARE_PROVIDER = "quiettuispare"
FOOTER = f"({PROVIDER}) scripted"
PASSAGE_HEAD = "先看第一段输出"
PASSAGE_BODY = "看完输出再决定下一步"
NARRATION = "第一条看完了,说一句再跑下一条"
THINKING = [f"{PASSAGE_HEAD}\n\n{PASSAGE_BODY}", "第一条跑完了,接着跑下一条", "信息够了,可以回答"]
COLUMNS, LINES = 150, 45
VISIBLE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][0-2A-Z]")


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
        step = sum(1 for message in request.get("messages") or [] if message.get("role") == "tool")
        time.sleep(0.3)
        if step >= len(COMMANDS):
            deltas, finish = [{"role": "assistant", "content": "", "reasoning_content": THINKING[-1]}, {"role": "assistant", "content": FINAL}], "stop"
        else:
            deltas = [{"role": "assistant", "content": "", "reasoning_content": THINKING[step]}]
            if step == 1:
                deltas.append({"role": "assistant", "content": NARRATION})
            deltas += [
                {"tool_calls": [{"index": 0, "id": f"call_{step + 1}", "type": "function", "function": {"name": "bash", "arguments": ""}}]},
                {"tool_calls": [{"index": 0, "function": {"arguments": json.dumps({"command": COMMANDS[step]})}}]},
            ]
            finish = "tool_calls"
        chunks = [{"choices": [{"index": 0, "delta": delta, "finish_reason": None}]} for delta in deltas]
        chunks.append({"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]})
        body = ("".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class Terminal:
    def __init__(self, pid: int, fd: int):
        self.pid, self.fd, self.raw, self.lock = pid, fd, bytearray(), threading.Lock()
        threading.Thread(target=self.drain, daemon=True).start()

    def drain(self):
        while True:
            try:
                if not select.select([self.fd], [], [], 0.2)[0]:
                    continue
                data = os.read(self.fd, 65536)
            except OSError:
                return
            if not data:
                return
            with self.lock:
                self.raw.extend(data)

    def size(self) -> int:
        with self.lock:
            return len(self.raw)

    def text(self) -> str:
        with self.lock:
            raw = bytes(self.raw)
        return VISIBLE.sub("", raw.decode("utf-8", "replace"))

    def settled(self) -> bool:
        before = self.size()
        time.sleep(1)
        return self.size() == before

    def wait(self, needle: str, limit: float = 90) -> bool:
        deadline = time.time() + limit
        while time.time() < deadline:
            if needle in self.text():
                return True
            time.sleep(0.3)
        return needle in self.text()

    def send(self, data: bytes) -> None:
        os.write(self.fd, data)

    def click(self, row: int) -> None:
        self.send(f"\x1b[<0;3;{row}M".encode())
        time.sleep(0.08)
        self.send(f"\x1b[<0;3;{row}m".encode())


def prepare(work: Path, package_root: Path, port: int) -> tuple[list[str], dict, Path]:
    home, agent, ext, scratch = (work / name for name in ("home", "agent", "ext", "scratch"))
    for path in (home, agent, ext / "node_modules", scratch, scratch / "tmp"):
        path.mkdir(parents=True)
    os.symlink(package_root / "node_modules" / "typebox", ext / "node_modules" / "typebox")
    shutil.copyfile(ROOT / "extensions" / "quiet-tui.ts", ext / "quiet-tui.ts")
    scripted = {"baseUrl": f"http://127.0.0.1:{port}/v1", "api": "openai-completions", "apiKey": "scripted", "models": [{"id": "scripted"}]}
    spare = {"baseUrl": "http://127.0.0.1:1/v1", "api": "openai-completions", "apiKey": "unused", "models": [{"id": "unused"}]}
    (agent / "models.json").write_text(json.dumps({"providers": {PROVIDER: scripted, SPARE_PROVIDER: spare}}))
    (agent / "settings.json").write_text(json.dumps({"hideThinkingBlock": True, "quietStartup": True}))
    flags = ["--no-extensions", "-e", str(ext / "quiet-tui.ts"), "--no-mcp", "--no-skills", "--no-prompt-templates", "--no-themes", "--no-context-files"]
    env = {"HOME": str(home), "PI_CODING_AGENT_DIR": str(agent), "TMPDIR": str(scratch / "tmp"), "TERM": "xterm-256color"}
    return flags, env, scratch


def fullscreen_session(pi: str, server: ThreadingHTTPServer, work: Path, package_root: Path) -> list[str]:
    flags, env, scratch = prepare(work, package_root, server.server_address[1])
    leader, follower = pty.openpty()
    fcntl.ioctl(follower, termios.TIOCSWINSZ, struct.pack("HHHH", LINES, COLUMNS, 0, 0))
    process = subprocess.Popen([pi, "--provider", PROVIDER, "--model", "scripted", "--offline", *flags], stdin=follower, stdout=follower, stderr=follower, cwd=scratch, env={**env, "PATH": os.environ["PATH"]}, start_new_session=True)
    os.close(follower)
    terminal = Terminal(process.pid, leader)
    try:
        if not terminal.wait(FOOTER, 90):
            return [f"全屏实例 90 秒内未看到底栏标记 {FOOTER!r};输出末尾: {terminal.text()[-500:]!r}"]
        deadline = time.time() + 30
        while time.time() < deadline and not terminal.settled():
            pass
        terminal.send(b"run the probe\r")
        if not terminal.wait(FINAL):
            return [f"全屏实例里脚本化会话没有跑完;输出末尾: {terminal.text()[-500:]!r}"]
        folded = terminal.text()
        problems = []
        if "▸ Thinking ×" not in folded:
            problems.append(f"全屏实例里没有出现循环概览行: {folded[-700:]!r}")
        if "Thinking..." in folded:
            problems.append("全屏实例里仍然画了 Thinking... 标签行——思考标签没被设空(ctx 只在事件处理器的第二个参数里)")
        if "OUT_ONE" in folded:
            problems.append("折叠态下工具输出铺在了屏幕上")
        for needle in ("▸ Thinking ×1 · Tools ×2", "▸ Thinking ×2 · Tools ×2"):
            if needle not in folded:
                problems.append(f"同一段正文只该封口一次,正文后的调用要并进后一组:应出现 {needle!r}(pi-aicontest 那种连续两个概览就是这个没守住);输出末尾: {folded[-300:]!r}")
        opened_row = None
        for row in range(3, 40):
            terminal.click(row)
            time.sleep(0.5)
            if "▾ Thinking ×" in terminal.text()[len(folded):]:
                opened_row = row
                break
        if opened_row is None:
            problems.append("逐行注入鼠标点击后循环都没有展开")
            return problems
        for needle in (PASSAGE_HEAD, "OUT_ONE", "$ printf"):
            if needle not in terminal.text():
                problems.append(f"展开后应出现 {needle!r}")
        before = len(terminal.text())
        terminal.click(opened_row + 1)
        time.sleep(0.5)
        if PASSAGE_BODY not in terminal.text()[before:]:
            problems.append("点击概览下面一行的思考段标题应把它展开")
        before = len(terminal.text())
        terminal.click(opened_row + 3)
        time.sleep(0.5)
        if process.poll() is not None:
            problems.append(f"点击已展开段落后的那一行,pi 进程退出了(exit {process.returncode})——行号被当成计划行号,越界取到空值")
            return problems
        before = len(terminal.text())
        terminal.click(opened_row + 2)
        time.sleep(0.5)
        if f"▸ {PASSAGE_HEAD}" not in terminal.text()[before:]:
            problems.append("点击已展开段落的正文行应收起该段,不能落回 pi 的单工具翻转")
        before = len(terminal.text())
        terminal.click(opened_row)
        time.sleep(0.5)
        if "▸ Thinking ×" not in terminal.text()[before:]:
            problems.append("再点一次概览位置应收起循环")
        return problems
    finally:
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(process.pid, sig)
                process.wait(timeout=10)
                break
            except (ProcessLookupError, subprocess.TimeoutExpired):
                continue
        os.close(leader)


def lint(pi: str, package_root: Path) -> list[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), ScriptedModel)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory(prefix="kit-quiet-tui-full-") as tmp:
            return fullscreen_session(pi, server, Path(tmp), package_root)
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    pi = pi_binary()
    if pi is None or pi_package_root(pi) is None:
        print(f"{NAME}: skip(无已安装的 pi)")
        sys.exit(0)
    try:
        found = lint(pi, pi_package_root(pi))
    except (OSError, subprocess.SubprocessError) as error:
        print(f"{NAME}: E2E 执行失败: {error}")
        sys.exit(1)
    for item in found:
        print(f"{NAME}: {item}")
    print(f"{NAME}: ok(真实全屏 TUI:循环折成一行、无 Thinking... 标签,鼠标点击展开再点收起)" if not found else "")
    sys.exit(1 if found else 0)
