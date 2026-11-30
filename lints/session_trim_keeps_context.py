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


def at(tree: dict, *path: str):
    for key in path:
        if not isinstance(tree, dict) or key not in tree:
            return None
        tree = tree[key]
    return tree


def check(real: dict) -> list[str]:
    problems = []
    before = real["before"]
    trimmed = real["trimmed"]
    after = trimmed["after"]
    outside = trimmed["outside"]
    report = trimmed.get("report") or {}
    if report != {"total": before["length"], "kept": at(real, "window", "warm"), "cold": outside, "fresh": outside, "refrozen": 0}:
        problems.append(f"按「留最近 2 次压缩」应把窗口外的条目冷掉,条目一条不少: {report} 窗口 {at(real, 'window')} 窗口外 {outside}")
    for key, label in (("context", "发给模型的消息"), ("thinking", "思考档位"), ("model", "模型"), ("name", "会话名"), ("label", "标签"), ("todo", "todo 状态"), ("length", "条目数"), ("count", "条目总数"), ("roots", "树的根数"), ("tree", "会话树"), ("lead", "链条开头"), ("stats", "底栏累计与花费拆分")):
        if after.get(key) != before.get(key):
            problems.append(f"裁剪前后{label}变了: {before.get(key)!r} → {after.get(key)!r}")
    if not trimmed["warmSame"]:
        problems.append("窗口里的条目应原样留在内存里(正文还是同一个对象),却被动了")
    if trimmed["cold"] != outside:
        problems.append(f"窗口外有正文的条目应全部变冷: 冷 {trimmed['cold']} / 窗口外 {outside}")
    if not all(equal and not cold for _, equal, cold in trimmed["sample"]):
        problems.append(f"冷条目被访问时应从会话文件读回原样正文: {trimmed['sample']}")
    if trimmed["notes"] != [f"会话历史已裁剪:共 {before['length']} 条,窗口外 {outside} 条只留骨架(留最近 2 次压缩;文件没动)"]:
        problems.append(f"裁剪时应提示一次: {trimmed['notes']}")
    file, was = trimmed["file"], real["fileBefore"]
    if file != was:
        problems.append(f"裁剪不许动会话文件: {was} → {file}")
    storm = real["storm"]
    if not storm["equal"] or storm["cold"] != 0:
        problems.append(f"整份读一遍(导出、/tree 这类)应读回全部原样正文: {storm}")
    retrim = real["retrim"]
    if at(retrim, "report") != {"total": before["length"], "kept": at(real, "window", "warm"), "cold": outside, "fresh": 0, "refrozen": outside} or at(retrim, "cold") != outside:
        problems.append(f"读回过的条目重裁时应再次变冷,且不算新裁: {retrim}")
    if at(retrim, "notes") != len(trimmed["notes"]):
        problems.append(f"重裁不该再提示: {retrim}")
    if not at(retrim, "stats"):
        problems.append("重裁后底栏累计与花费拆分变了")
    appended = real["appended"]
    if at(appended, "after", "length") != before["length"] + 1 or at(appended, "file", "lines") != was["lines"] + 1 or at(appended, "after", "context") == before["context"] or at(appended, "after", "stats") != before["stats"]:
        problems.append(f"裁剪后应照常追加并进入上下文: {at(appended, 'after', 'length')} 行 {at(appended, 'file', 'lines')}")
    forked = real["forked"]
    if any(forked.get(key) != at(appended, "after", key) for key in ("context", "thinking", "model", "name", "label", "todo", "length")) or not forked.get("full") or forked.get("missing") != ["label"]:
        problems.append(f"/fork 出来的新会话应带着同样的上下文与全部原样正文(只有标签条目由 pi 重建): full={forked.get('full')} missing={forked.get('missing')}")
    reopened = real["reopened"]
    if at(reopened, "report", "fresh") != outside or at(reopened, "after") != at(appended, "after") or at(reopened, "file") != at(appended, "file"):
        problems.append(f"重开再裁结果应与上次裁完逐项相同,文件不动: {at(reopened, 'report')}")
    for key, label in (("untouched", "可裁的前缀没超过阈值的小会话"), ("memory", "不落盘的会话"), ("disabled", "设置里关掉时")):
        if "report" in real[key] or not real[key].get("same", True) or real[key].get("diff"):
            problems.append(f"{label}不该裁: {real[key]}")
    lost = real["lost"]
    if not at(lost, "fresh") or at(lost, "values") != [[], []] or len(at(lost, "warns") or []) != 1 or "读不回来" not in at(lost, "warns")[0]:
        problems.append(f"正文从文件里读不回来时应退成空值,并只告警一次: {lost}")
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
    print(f"{NAME}: ok(真实 SessionManager 上冷条目:条目一条不少,底栏累计、会话树、发给模型的消息、档位、模型、会话名、标签、todo 逐项不变;冷条目按需从文件读回原样正文,读回后重裁再次变冷;文件不动;小会话/不落盘/关闭时不裁,读不回来必出声)" if not found else "")
    sys.exit(1 if found else 0)
