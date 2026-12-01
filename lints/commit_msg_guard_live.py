#!/usr/bin/env python3
import os
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LOCAL = ROOT / ".git" / "hooks" / "commit-msg"
REJECTED = (
    "feat: x\n\nCo-Authored-By: Claude Code <noreply@anthropic.com>\n",
    "feat: x\n\nCo-authored-by: claude\n",
    "feat: x\n\nSigned-off-by: a <a@b.c>\n\n🤖 Generated with [Claude Code](https://claude.com/claude-code)\n",
)
ACCEPTED = ("fix: 普通提交\n", "feat: x\n\nCo-Authored-By: Some One <someone@example.com>\n")


def effective_dir() -> Path:
    configured = subprocess.run(["git", "config", "--get", "core.hooksPath"], cwd=ROOT, capture_output=True, text=True, timeout=60)
    if configured.returncode == 0 and configured.stdout.strip():
        return Path(os.path.expanduser(configured.stdout.strip()))
    resolved = subprocess.run(["git", "rev-parse", "--git-path", "hooks"], cwd=ROOT, capture_output=True, text=True, check=True, timeout=60)
    return Path(resolved.stdout.strip())


def exits(hook: Path, message: str) -> int:
    with tempfile.NamedTemporaryFile("w", suffix=".txt", encoding="utf-8") as handle:
        handle.write(message)
        handle.flush()
        return subprocess.run([str(hook), handle.name], cwd=ROOT, capture_output=True, text=True, timeout=60).returncode


def main() -> int:
    hook = effective_dir() / "commit-msg"
    if not os.access(hook, os.X_OK):
        if LOCAL.exists():
            print(f"commit_msg_guard_live: 仓内的 {LOCAL} 被 core.hooksPath 架空——生效的钩子目录里没有 commit-msg,AI 署名会静默放行")
            return 1
        print("commit_msg_guard_live: skip(没有 commit-msg 钩子,可跑 scripts/enable-gate.sh 装上)")
        return 0
    problems = [f"带 AI 署名的消息被放行: {' '.join(message.split())!r}" for message in REJECTED if exits(hook, message) == 0]
    problems += [f"普通消息被误拒: {' '.join(message.split())!r}" for message in ACCEPTED if exits(hook, message) != 0]
    for item in problems:
        print(f"commit_msg_guard_live: {item}")
    print("commit_msg_guard_live: ok" if not problems else "")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
