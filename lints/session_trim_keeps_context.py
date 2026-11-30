#!/usr/bin/env python3
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DRIVER = ROOT / "tests" / "session_trim_driver.mjs"
NAME = "session_trim_keeps_context"
BUILD = {"rounds": 60, "pad": 40, "compactions": 3, "keptBack": 4}
SETTINGS = {"sessionTrim": {"keepCompactions": 2, "minEntries": 10}}
LEAD = ["session_info", "thinking_level_change", "model_change", "custom:subagents:record", "message", "message"]


def pi_package_root() -> Path | None:
    binary = shutil.which("pi") or str(Path.home() / ".local" / "bin" / "pi")
    if not Path(binary).exists():
        return None
    for parent in Path(binary).resolve().parents:
        if (parent / "node_modules" / "typebox" / "package.json").exists():
            return parent
    return None


def drive(scenario: str, spec: dict) -> dict:
    root = pi_package_root()
    if root is None:
        raise LookupError("找不到已安装的 pi 包根")
    result = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", str(DRIVER), scenario],
        input=json.dumps(spec),
        capture_output=True,
        text=True,
        cwd=ROOT,
        timeout=240,
        env={**os.environ, "PI_PACKAGE_ROOT": str(root)},
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr[-800:])
    return json.loads(result.stdout)


def replay(source: str | None = None, settings: dict | None = None, todo: str | None = None) -> dict:
    with tempfile.TemporaryDirectory(prefix="kit-session-trim-") as tmp:
        return drive("real", {"dir": tmp, "build": BUILD, "settings": settings or SETTINGS, "source": source, "todo": todo})["real"]


def check(real: dict) -> list[str]:
    problems = []
    before = real["before"]
    trimmed = real["trimmed"]
    after = trimmed["after"]
    if trimmed.get("report") != {"dropped": before["length"] - 61, "kept": 62}:
        problems.append(f"按「留最近 2 次压缩」应把内存里的条目裁到 62 条: {trimmed.get('report')}")
    for key, label in (("context", "发给模型的消息"), ("thinking", "思考档位"), ("model", "模型"), ("name", "会话名"), ("label", "标签"), ("todo", "todo 状态")):
        if after.get(key) != before.get(key):
            problems.append(f"裁剪前后{label}变了: {before.get(key)!r} → {after.get(key)!r}")
    if after.get("lead") != LEAD:
        problems.append(f"链条前面应只剩会话名、最近一次档位与模型变更、子代理记录,然后是窗口: {after['lead']}")
    if after["roots"] != 1 or after["count"] != after["length"]:
        problems.append(f"裁剪后应是一条单一根的链: roots={after['roots']} count={after['count']} length={after['length']}")
    if trimmed["snapshots"] != 1 or trimmed["calls"] != [[144, 57], [146, 59]]:
        problems.append(f"每次裁剪前都应先跑完所有检查点(todo 落一份快照;首次窗口 57 条,重开后 59 条): snapshots={trimmed['snapshots']} calls={trimmed['calls']}")
    replaced = real["replaced"]
    if replaced.get("report") is None or replaced["snapshots"] != 1 or replaced["stale"] != 0 or replaced["fresh"] != 0:
        problems.append(f"换过会话后(旧实例的 pi 已失效)仍应裁剪,且只由在岗的 todo 检查点落一份快照: {replaced}")
    unloaded = real["unloaded"]
    if unloaded.get("report") is None or unloaded["snapshots"] != 0:
        problems.append(f"todo 实例退场后不该再调用它的检查点: {unloaded}")
    file, was = trimmed["file"], real["fileBefore"]
    if file["head"] != was["head"] or file["lines"] != was["lines"] + 1:
        problems.append(f"会话文件只许追加一行快照,原有内容一个字节不动: {was} → {file}")
    appended = real["appended"]
    if appended["after"]["length"] != 63 or appended["file"]["lines"] != was["lines"] + 2 or appended["after"]["context"] == before["context"]:
        problems.append(f"裁剪后应照常追加并进入上下文: {appended}")
    forked = real["forked"]
    if any(forked.get(key) != appended["after"].get(key) for key in ("context", "thinking", "model", "name", "label", "todo", "length")):
        problems.append(f"/fork 出来的新会话应带着同样的上下文: {forked}")
    reopened = real["reopened"]
    if reopened["snapshots"] != 1 or reopened["after"]["branch"] != appended["after"]["branch"]:
        problems.append(f"重开再裁不应重复落快照,内存里的链应与上次裁完逐条相同: snapshots={reopened['snapshots']}")
    for key, label in (("untouched", "可裁的前缀没超过阈值的小会话"), ("failing", "检查点抛错时"), ("memory", "不落盘的会话"), ("disabled", "设置里关掉时")):
        if "report" in real[key] or not real[key].get("same", True):
            problems.append(f"{label}不该裁: {real[key]}")
    if not any(note.startswith("会话没裁:「failing」") for note in real["failing"].get("notes", [])):
        problems.append(f"检查点失败导致没裁时必须出声告警: {real['failing'].get('notes')}")
    return problems


def lint() -> list[str]:
    return check(replay())


if __name__ == "__main__":
    if shutil.which("node") is None or pi_package_root() is None:
        print(f"{NAME}: skip(无 node 或无已安装的 pi)")
        sys.exit(0)
    try:
        found = lint()
    except (LookupError, RuntimeError, json.JSONDecodeError, KeyError, TypeError, IndexError, subprocess.TimeoutExpired) as error:
        print(f"{NAME}: 执行失败: {error}")
        sys.exit(1)
    for item in found:
        print(f"{NAME}: {item}")
    print(f"{NAME}: ok(真实 SessionManager 上裁剪:模型可见上下文、档位、模型、会话名、标签、todo 状态逐项不变;文件只追加;换过会话后照裁且旧实例不再被调用;小会话/检查点失败/不落盘/关闭时不裁,失败必出声)" if not found else "")
    sys.exit(1 if found else 0)
