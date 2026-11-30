#!/usr/bin/env python3
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "thinking_effort_wire"
EXTENSION = ROOT / "extensions" / "thinking-effort.ts"
LEVEL_MAP = {"high": "high", "low": "low", "max": "max", "medium": None, "minimal": None, "off": None, "xhigh": None}
SWITCHABLE_MAP = {**LEVEL_MAP, "off": "off"}
COST = {"cacheRead": 0, "cacheWrite": 0, "input": 0, "output": 0}
CHAT, MESSAGES = "auto/glm-probe", "zcode/glm-probe"
SWITCHABLE = "zcode/glm-switchable"
CAPTURED = []
LOCK = threading.Lock()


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
        with LOCK:
            CAPTURED.append(json.loads(raw or b"{}"))
        anthropic = "/messages" in self.path
        events = [
            {"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant", "model": "scripted", "content": [], "stop_reason": None, "stop_sequence": None, "usage": {"input_tokens": 10, "output_tokens": 1}}},
            {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
            {"type": "content_block_delta", "index": 0, "delta": {"type": "text_delta", "text": "ok"}},
            {"type": "content_block_stop", "index": 0},
            {"type": "message_delta", "delta": {"stop_reason": "end_turn", "stop_sequence": None}, "usage": {"output_tokens": 1}},
            {"type": "message_stop"},
        ]
        chunks = [
            {"id": "c", "object": "chat.completion.chunk", "created": 1, "model": "scripted", "choices": [{"index": 0, "delta": {"role": "assistant", "content": "ok"}, "finish_reason": None}]},
            {"id": "c", "object": "chat.completion.chunk", "created": 1, "model": "scripted", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 10, "completion_tokens": 1, "total_tokens": 11}},
        ]
        if anthropic:
            stream = "".join(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n" for event in events).encode()
        else:
            stream = ("".join(f"data: {json.dumps(chunk)}\n\n" for chunk in chunks) + "data: [DONE]\n\n").encode()
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(stream)))
        self.end_headers()
        self.wfile.write(stream)


def prepare(work: Path, port: int) -> tuple[Path, Path, Path]:
    agent, scratch, tmp = work / "agent", work / "scratch", work / "tmp"
    for path in (agent, scratch, tmp):
        path.mkdir()
    models = [
        {"id": CHAT, "name": "GLM · routing group", "reasoning": True, "input": ["text", "image"], "cost": COST, "contextWindow": 1000000, "maxTokens": 128000, "thinkingLevelMap": LEVEL_MAP},
        {"id": MESSAGES, "name": "GLM · ZCode", "api": "anthropic-messages", "baseUrl": f"http://127.0.0.1:{port}", "reasoning": True, "input": ["text", "image"], "contextWindow": 1000000, "maxTokens": 128000, "thinkingLevelMap": LEVEL_MAP},
        {"id": SWITCHABLE, "name": "GLM · switchable", "api": "anthropic-messages", "baseUrl": f"http://127.0.0.1:{port}", "reasoning": True, "input": ["text", "image"], "contextWindow": 1000000, "maxTokens": 128000, "thinkingLevelMap": SWITCHABLE_MAP},
    ]
    provider = {"api": "openai-completions", "apiKey": "scripted", "baseUrl": f"http://127.0.0.1:{port}/v1", "compat": {"sendSessionAffinityHeaders": True}, "models": models}
    (agent / "models.json").write_text(json.dumps({"providers": {"magpie": provider}}))
    (agent / "settings.json").write_text(json.dumps({"quietStartup": True}))
    return agent, scratch, tmp


def request_for(pi: str, server: ThreadingHTTPServer, model: str, level: str, extension: Path | None) -> dict:
    work = Path(tempfile.mkdtemp(prefix="kit-effort-wire-"))
    agent, scratch, tmp = prepare(work, server.server_address[1])
    loaded = [] if extension is None else ["-e", str(extension)]
    command = [pi, "-p", "--provider", "magpie", "--model", model, "--thinking", level, "--no-extensions", *loaded, "--no-skills", "--no-prompt-templates", "--no-themes", "--no-context-files", "--no-mcp", "say hi"]
    env = {**os.environ, "PI_CODING_AGENT_DIR": str(agent), "TMPDIR": str(tmp)}
    with LOCK:
        before = len(CAPTURED)
    result = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True, text=True, cwd=scratch, env=env, timeout=120)
    shutil.rmtree(work, ignore_errors=True)
    if result.returncode != 0:
        raise RuntimeError(f"pi -p({model} {level}) 退出码 {result.returncode}: {result.stderr[-400:]}")
    with LOCK:
        captured = [body for body in CAPTURED[before:] if body.get("model") == model]
    if not captured:
        raise RuntimeError(f"pi -p({model} {level}) 没有发出请求: {result.stderr[-300:]}")
    return captured[0]


def shape(body: dict) -> dict:
    return {key: body[key] for key in ("thinking", "output_config", "reasoning_effort", "max_tokens", "max_completion_tokens") if key in body}


def expect(server, pi: str, extension: Path | None, model: str, level: str) -> tuple[dict, dict]:
    body = request_for(pi, server, model, level, extension)
    if model == CHAT:
        wanted = {"reasoning_effort": level, "max_completion_tokens": 128000}
    elif level == "max" and extension is not None:
        wanted = {"thinking": {"type": "adaptive", "display": "summarized"}, "output_config": {"effort": "max"}, "max_tokens": 128000}
    elif level == "off":
        wanted = {"thinking": {"type": "disabled"}, "max_tokens": 128000}
    else:
        budget = {"low": 2048, "medium": 8192, "high": 16384}.get(level, 16384)
        wanted = {"thinking": {"type": "enabled", "budget_tokens": budget, "display": "summarized"}, "max_tokens": 128000}
    return shape(body), wanted


CASES = {
    "pi-alone": (MESSAGES, "max", None),
    "max-lifted": (MESSAGES, "max", EXTENSION),
    "high-kept": (MESSAGES, "high", EXTENSION),
    "low-kept": (MESSAGES, "low", EXTENSION),
    "off-kept": (SWITCHABLE, "off", EXTENSION),
    "chat-untouched": (CHAT, "max", EXTENSION),
}
LABELS = {
    "pi-alone": "pi 1.7.0 的前提变了:anthropic 预算模式下 max 与 high 的请求已不相同",
    "max-lifted": "声明了 max 的 anthropic 模型在 max 档应改发 adaptive + output_config.effort",
    "high-kept": "high 档没有信息丢失,应保持预算模式原样",
    "low-kept": "low 档没有信息丢失,应保持预算模式原样",
    "off-kept": "off 档应原样发 disabled,不能被改成 effort",
    "chat-untouched": "openai-completions 的模型本来就把档位原样发出,不该被改",
}


def lint(pi: str, extension: Path | None = None, only: list[str] | None = None) -> list[str]:
    server = ThreadingHTTPServer(("127.0.0.1", 0), ScriptedModel)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    problems = []
    try:
        for name, (model, level, loaded) in CASES.items():
            if only and name not in only:
                continue
            got, wanted = expect(server, pi, extension if loaded is not None else None, model, level)
            if got != wanted:
                problems.append(f"{LABELS[name]}:应发 {json.dumps(wanted, ensure_ascii=False)},实发 {json.dumps(got, ensure_ascii=False)}")
    finally:
        server.shutdown()
        server.server_close()
    return problems


if __name__ == "__main__":
    pi = pi_binary()
    if pi is None or pi_package_root(pi) is None:
        print(f"{NAME}: skip(无已安装的 pi)")
        sys.exit(0)
    try:
        found = lint(pi, EXTENSION)
    except (OSError, RuntimeError, subprocess.SubprocessError) as error:
        print(f"{NAME}: E2E 执行失败: {error}")
        sys.exit(1)
    for item in found:
        print(f"{NAME}: {item}")
    print(f"{NAME}: ok(真实 pi 对线:anthropic 预算模式下的 max 改发 output_config.effort,high/low/off 与 openai 路原样)" if not found else "")
    sys.exit(1 if found else 0)
