#!/usr/bin/env python3
import importlib.util
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "memory_child_session_shares_connection"
PROVIDER = "mempoolprobe"
MARKER = "MEMPOOL_PROBE_CHILD"
CHILD_TEXT = "mempool probe child text"
FINAL_TEXT = "MEMPOOL_PROBE_DONE"


def helper(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "lints" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


kit = helper("subagents_kit_rpc_real_session")


def user_text(request: dict) -> str:
    return " ".join(str(message.get("content")) for message in request.get("messages") or [] if message.get("role") == "user")


def answered(request: dict) -> int:
    return sum(1 for message in request.get("messages") or [] if message.get("role") == "tool")


class ScriptedModel(kit.ScriptedModel):
    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        request = json.loads(raw or b"{}")
        if MARKER in user_text(request):
            if answered(request) == 0:
                arguments = {"name": "mempool-probe", "description": "mempool probe", "type": "reference", "body": "probe body"}
                deltas = [
                    {"role": "assistant", "content": "", "tool_calls": [{"index": 0, "id": "call_mem_1", "type": "function", "function": {"name": "memory_save", "arguments": ""}}]},
                    {"tool_calls": [{"index": 0, "function": {"arguments": json.dumps(arguments)}}]},
                ]
                finish = "tool_calls"
            else:
                deltas, finish = [{"role": "assistant", "content": CHILD_TEXT}], "stop"
        elif answered(request) == 0 and "run the child" in user_text(request):
            arguments = {"prompt": f"{MARKER}: save a memory then report done", "description": "mempool probe child", "subagent_type": "general-purpose"}
            deltas = [
                {"role": "assistant", "content": "", "tool_calls": [{"index": 0, "id": "call_agent_1", "type": "function", "function": {"name": "Agent", "arguments": ""}}]},
                {"tool_calls": [{"index": 0, "function": {"arguments": json.dumps(arguments)}}]},
            ]
            finish = "tool_calls"
        else:
            deltas, finish = [{"role": "assistant", "content": FINAL_TEXT}], "stop"
        chunks = [{"choices": [{"index": 0, "delta": delta, "finish_reason": None}]} for delta in deltas]
        chunks.append({"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]})
        chunks.append({"choices": [], "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})
        self.send_body(("".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n").encode(), "text/event-stream")


def isolated_env() -> dict:
    return {key: value for key, value in os.environ.items() if not key.startswith("A2A_")}


def index_handles(pid: int, memory_root: Path) -> int:
    try:
        entries = os.listdir(f"/proc/{pid}/fd")
    except OSError:
        return -1
    count = 0
    for fd in entries:
        try:
            target = os.readlink(f"/proc/{pid}/fd/{fd}")
        except OSError:
            continue
        if target.startswith(f"{memory_root}/") and target.endswith("/.index.db"):
            count += 1
    return count


def lint(pi: str, subagents: Path) -> tuple[list[str], list[int]]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), ScriptedModel)
    server.requests = []
    server.state_lock = threading.Lock()
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    readings: list[int] = []
    lines: list[str] = []
    errors: list[str] = []
    try:
        with tempfile.TemporaryDirectory(prefix="kit-mempool-") as tmp:
            workdir = Path(tmp)
            home, agent, cwd, scratch = (workdir / name for name in ("home", "agent", "cwd", "tmp"))
            for path in (home, agent / "extensions", cwd, scratch):
                path.mkdir(parents=True)
            shutil.copyfile(ROOT / "extensions" / "memory.ts", agent / "extensions" / "memory.ts")
            (agent / "models.json").write_text(
                json.dumps({"providers": {PROVIDER: {"baseUrl": f"http://127.0.0.1:{server.server_address[1]}/v1", "api": "openai-completions", "apiKey": "scripted", "models": [{"id": "scripted"}]}}})
            )
            (agent / "settings.json").write_text(json.dumps({"quietStartup": True, "retry": {"enabled": False}}))
            proc = subprocess.Popen(
                [
                    pi, "--provider", PROVIDER, "--model", "scripted", "--offline", "-e", str(subagents),
                    "--no-mcp", "--no-skills", "--no-prompt-templates", "--no-themes", "--no-context-files", "--mode", "rpc",
                ],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=cwd,
                env={**isolated_env(), "HOME": str(home), "PI_CODING_AGENT_DIR": str(agent), "TMPDIR": str(scratch)},
                start_new_session=True,
            )
            for stream, sink in ((proc.stdout, lines), (proc.stderr, errors)):
                threading.Thread(target=lambda stream=stream, sink=sink: [sink.append(line.rstrip("\n")) for line in stream], daemon=True).start()

            def agent_ends() -> int:
                return sum(1 for line in lines if '"type":"agent_end"' in line)

            def parent_finals() -> int:
                return sum(1 for line in lines if f'"text":"{FINAL_TEXT}"' in line)

            def prompt(message: str, timeout: float = 90) -> bool:
                before_ends, before_finals = agent_ends(), parent_finals()
                try:
                    proc.stdin.write(json.dumps({"id": "prompt", "type": "prompt", "message": message}) + "\n")
                    proc.stdin.flush()
                except (BrokenPipeError, OSError):
                    return False
                deadline = time.time() + timeout
                while time.time() < deadline and proc.poll() is None:
                    if agent_ends() > before_ends and parent_finals() > before_finals:
                        return True
                    time.sleep(0.2)
                return False

            try:
                memory_root = home / ".agents" / "memory"
                deadline = time.time() + 60
                while time.time() < deadline and proc.poll() is None and index_handles(proc.pid, memory_root) == 0:
                    time.sleep(0.5)
                readings.append(index_handles(proc.pid, memory_root))
                prompt("run the child")
                time.sleep(3)
                readings.append(index_handles(proc.pid, memory_root))
                prompt("say done")
                time.sleep(1)
                readings.append(index_handles(proc.pid, memory_root))
            finally:
                if proc.poll() is None:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except OSError:
                        proc.kill()
                proc.wait()
    finally:
        server.shutdown()
        server.server_close()
    problems: list[str] = []
    tool_calls = sum(1 for line in lines if '"name":"memory_save"' in line)
    if tool_calls == 0:
        problems.append(f"子代理没有调到 memory_save(工具调用行 {tool_calls}),本轮没有覆盖到子会话开库的路径")
    if readings != [1, 2, 2]:
        problems.append(f"全局库+项目库的主文件句柄数 {readings} 应为 [1, 2, 2](启动后全局库一条;子代理写项目库后两库各一条)——子会话自开连接后,被清理时主文件 fd 挂进 sqlite 的 pending 列表,主会话常驻就永不归还(aicontest 跑 19 小时每库累积 9 个)")
    stderr = "".join(errors)
    if "memory" in stderr and "error" in stderr.lower():
        problems.append(f"真实会话里 memory 扩展报错: {stderr.strip()[-400:]}")
    return problems, readings


if __name__ == "__main__":
    pi = kit.pi_binary()
    if pi is None:
        print(f"{NAME}: skip(默认路径下无 pi)")
        sys.exit(0)
    package_root = kit.pi_package_root(pi)
    entry, source, scratch = kit.resolve_entry()
    if package_root is None or entry is None:
        print(f"{NAME}: skip(找不到 pi 包根目录或 pi-subagents)")
        sys.exit(0)
    readings: list[int] = []
    try:
        found, readings = lint(pi, entry)
    except (RuntimeError, json.JSONDecodeError, KeyError, OSError, subprocess.TimeoutExpired) as error:
        print(f"{NAME}: E2E 执行失败: {error}")
        sys.exit(1)
    finally:
        if scratch is not None:
            shutil.rmtree(scratch, ignore_errors=True)
    for item in found:
        print(f"{NAME}: {item}")
    print(f"{NAME}: ok(被测源 {source};主/子会话各加载一份扩展,两库主句柄 {readings},每库全程一条连接)" if not found else "")
    sys.exit(1 if found else 0)
