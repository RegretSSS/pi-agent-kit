#!/usr/bin/env python3
import importlib.util
import json
import os
import re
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
NAME = "subagents_child_session_role_real_session"
PROVIDER = "childroleprobe"
MARKER = "CHILD_ROLE_PROBE_CHILD"
CHILD_TEXT = "child role probe child text"
FINAL_TEXT = "CHILD_ROLE_PROBE_DONE"
ROLE = "pi-subagents.in-child-session"
TAIL = re.compile(r"#[0-9a-f]{8}$")

CONSUMER = """import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
import { appendFileSync } from "node:fs";
const ROLE: unique symbol = Symbol.for("pi-subagents.in-child-session");
type Holder = typeof globalThis & { [ROLE]?: () => boolean };
const role = (globalThis as Holder)[ROLE];
const read = () => (typeof role === "function" ? role() : undefined);
const topLevel = read();
export default function (pi: ExtensionAPI) {
\tconst factory = read();
\tpi.on("session_start", (_event, ctx) => {
\t\tappendFileSync(process.env.CHILD_ROLE_LOG ?? "", JSON.stringify({ factory, topLevel, start: read(), name: ctx.sessionManager.getSessionName?.() ?? "" }) + "\\n");
\t});
}
"""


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
            deltas, finish = [{"role": "assistant", "content": CHILD_TEXT}], "stop"
        elif answered(request) == 0:
            arguments = {"prompt": f"{MARKER}: report done", "description": "child role probe child", "subagent_type": "general-purpose"}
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


def run_session(pi: str, subagents: Path | None, server: ThreadingHTTPServer, workdir: Path) -> tuple[list[dict], str]:
    home, agent, cwd, tmp = (workdir / name for name in ("home", "agent", "cwd", "tmp"))
    for path in (home, agent / "extensions", cwd, tmp):
        path.mkdir(parents=True)
    consumer = agent / "extensions" / "consumer.ts"
    consumer.write_text(CONSUMER)
    (agent / "models.json").write_text(
        json.dumps({"providers": {PROVIDER: {"baseUrl": f"http://127.0.0.1:{server.server_address[1]}/v1", "api": "openai-completions", "apiKey": "scripted", "models": [{"id": "scripted"}]}}})
    )
    (agent / "settings.json").write_text(json.dumps({"quietStartup": True, "retry": {"enabled": False}}))
    log = workdir / "roles.jsonl"
    log.write_text("")
    extra = ["-e", str(subagents)] if subagents is not None else []
    proc = subprocess.Popen(
        [
            pi, "--provider", PROVIDER, "--model", "scripted", "--offline", "--no-extensions", *extra, "-e", str(consumer),
            "--no-mcp", "--no-skills", "--no-prompt-templates", "--no-themes", "--no-context-files", "--mode", "rpc",
        ],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=cwd,
        env={**isolated_env(), "HOME": str(home), "PI_CODING_AGENT_DIR": str(agent), "TMPDIR": str(tmp), "CHILD_ROLE_LOG": str(log)},
        start_new_session=True,
    )
    lines: list[str] = []
    errors: list[str] = []
    for stream, sink in ((proc.stdout, lines), (proc.stderr, errors)):
        threading.Thread(target=lambda stream=stream, sink=sink: [sink.append(line.rstrip("\n")) for line in stream], daemon=True).start()
    try:
        time.sleep(2.5)
        try:
            proc.stdin.write(json.dumps({"id": "prompt", "type": "prompt", "message": "run the child"}) + "\n")
            proc.stdin.flush()
        except (BrokenPipeError, OSError):
            pass
        deadline = time.time() + 90
        while time.time() < deadline and proc.poll() is None and not any('"type":"agent_end"' in line for line in lines):
            time.sleep(0.2)
    finally:
        if proc.poll() is None:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except OSError:
                proc.kill()
        proc.wait()
    records = [json.loads(line) for line in log.read_text().splitlines() if line.strip()]
    return records, "".join(errors)


def problems_for(label: str, records: list[dict], stderr: str) -> list[str]:
    if re.search(r"(extension|consumer|subagents)[^\n]*(error|failed)", stderr, re.IGNORECASE):
        return [f"{label}: 真实会话里扩展报错: {stderr.strip()[-400:]}"]
    if any(record.get("factory") is None for record in records):
        return [f"{label}: 有扩展实例在工厂里读不到 globalThis[Symbol.for('{ROLE}')]——pi-subagents 加载了却不发布子会话现职信号: {json.dumps(records, ensure_ascii=False)[:300]}"]
    return []


def lint(pi: str, subagents: Path) -> tuple[list[str], list[tuple]]:
    problems = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), ScriptedModel)
    server.requests = []
    server.state_lock = threading.Lock()
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory(prefix="kit-child-role-") as tmp:
            with_subagents, stderr = run_session(pi, subagents, server, Path(tmp) / "with")
        with tempfile.TemporaryDirectory(prefix="kit-child-role-") as tmp:
            without, stderr_without = run_session(pi, None, server, Path(tmp) / "without")
    finally:
        server.shutdown()
        server.server_close()
    problems += problems_for("带 pi-subagents", with_subagents, stderr)
    if not problems:
        children = [record for record in with_subagents if TAIL.search(record["name"])]
        mains = [record for record in with_subagents if not TAIL.search(record["name"])]
        if len(children) != 1 or len(mains) != 1:
            problems.append(f"应正好一个主会话实例和一个子会话实例(子会话名以 #8 位十六进制收尾),实际 {json.dumps(with_subagents, ensure_ascii=False)[:300]}")
        elif children[0].get("factory") is not True:
            problems.append(f"子会话里的扩展实例在工厂里应读到 true,实际 {children[0].get('factory')}")
        elif mains[0].get("factory") is not False:
            problems.append(f"主会话里的扩展实例在工厂里应读到 false,实际 {mains[0].get('factory')}")
        elif any(record.get("start") is not False for record in with_subagents):
            problems.append(f"session_start 时已离开子上下文,两处都应读到 false——契约「只在工厂期可靠」变了,要同步 a2a-inbox 与 tasks.ts 的取值时机: {json.dumps(with_subagents, ensure_ascii=False)[:300]}")
    if re.search(r"(extension|consumer)[^\n]*(error|failed)", stderr_without, re.IGNORECASE):
        problems.append(f"不带 pi-subagents: 扩展报错: {stderr_without.strip()[-400:]}")
    elif len(without) != 1 or without[0].get("factory") is not None or without[0].get("start") is not None:
        problems.append(f"没装 pi-subagents 时信号应是 undefined(没有 pi-subagents 就没有子会话),实际 {json.dumps(without, ensure_ascii=False)[:300]}")
    children = [record for record in with_subagents if TAIL.search(record["name"])]
    if children and children[0].get("topLevel") is True:
        problems.append(f"模块顶层竟读到了 true——pi 不再按路径跨会话记忆扩展模块了,契约说明里「顶层读的是主会话加载那一刻的值」要改: {json.dumps(children[0], ensure_ascii=False)[:200]}")
    return problems, [(record["name"][:12], record.get("factory"), record.get("topLevel")) for record in with_subagents]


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
    readings = []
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
    print(f"{NAME}: ok(被测源 {source};子会话工厂期 true、主会话 false、session_start 时已离开子上下文、未装时 undefined;各实例工厂期/模块顶层读数 {readings})" if not found else "")
    sys.exit(1 if found else 0)
