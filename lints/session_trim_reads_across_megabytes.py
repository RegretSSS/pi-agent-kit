#!/usr/bin/env python3
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "session_trim_reads_across_megabytes"
SCENARIO = "edge"
SOURCE = ROOT / "extensions" / "session-trim.ts"
FIXED = "carry = from === data.length ? NOTHING : Buffer.from(data.subarray(from));"
BROKEN = "carry = data.subarray(from);"
LOST = "跨 1 MiB 边界的那一行被裁剪后读不回原样正文"


def helper(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "lints" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def replay(source: Path) -> dict:
    with tempfile.TemporaryDirectory(prefix="kit-trim-edge-") as work:
        return helper("session_trim_keeps_context").drive(SCENARIO, {"dir": work, "source": str(source)})[SCENARIO]


def deviations(out: dict) -> list[str]:
    found = []
    if out["ready"] != {"straddles": True, "line": 2000, "fullBlock": True}:
        found.append(f"夹具应让一行正好跨过 1 MiB 的边界、其后跟着满满一块: {out['ready']}")
    if not out["outside"] or out["cold"] != out["outside"]:
        found.append(f"窗口外的条目应全部变冷: 冷 {out['cold']} / 窗口外 {out['outside']}")
    if not out["whole"]:
        found.append(f"{LOST}(尾段留在复用的读缓冲里,下一次读盖到它就冲掉了)")
    if out["others"]:
        found.append(f"窗口外另有 {out['others']} 条读不回原样正文")
    if out["warns"]:
        found.append(f"正文都读得回时不该告警: {out['warns']} 条")
    return found


def reverted(source: str) -> list[str]:
    with tempfile.TemporaryDirectory(prefix="kit-trim-edge-old-") as hold:
        old = Path(hold) / "session-trim.ts"
        old.write_text(source.replace(FIXED, BROKEN))
        return deviations(replay(old))


def problems() -> list[str]:
    found = deviations(replay(SOURCE))
    source = SOURCE.read_text()
    if FIXED not in source:
        return [*found, f"extensions/session-trim.ts 里找不到 {FIXED!r}——写法变了,本 lint 的还原串要跟着改"]
    red = reverted(source)
    if not any(LOST in item for item in red) or any(LOST not in item and "告警" not in item for item in red):
        found.append(f"把尾段还原成读缓冲的视图再重放,「{LOST}」没有重现,或夹具走样——这条 lint 抓不住它要抓的问题: {red}")
    return found


def main() -> int:
    if shutil.which("node") is None or helper("session_trim_keeps_context").pi_package_root() is None:
        print(f"{NAME}: skip(无 node 或无已安装的 pi)")
        return 0
    try:
        found = problems()
    except (LookupError, RuntimeError, json.JSONDecodeError, KeyError, TypeError, IndexError, OSError, subprocess.TimeoutExpired) as error:
        print(f"{NAME}: 执行失败: {error}")
        return 1
    for item in found:
        print(f"{NAME}: {item}")
    print(f"{NAME}: ok(真实 SessionManager 写出的会话文件里,跨 1 MiB 边界、其后还跟着满满一块的那一行,裁剪后照样读回原样正文,不告警)" if not found else "")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
