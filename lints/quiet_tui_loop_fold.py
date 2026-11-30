#!/usr/bin/env python3
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DRIVER = ROOT / "tests" / "quiet_tui_driver.mjs"
NAME = "quiet_tui_loop_fold"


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


def rows(snapshot: dict) -> list[str]:
    return [line.strip() for line in snapshot["text"]]


def crashed(record: dict) -> list[str]:
    if record.get("crashed"):
        return [f"剧本执行时抛了异常(真机上会把 pi 带崩): {str(record['crashed'])[:300]}"]
    return []


def check_mouse(mouse: dict) -> list[str]:
    problems = crashed(mouse)
    if problems:
        return problems
    if mouse.get("open") != {"height": 4, "handled": [1, 2, 3], "threw": None}:
        problems.append(f"段落展开时每一条输出行都应命中它所属的计划行(正文行也算),越界与负数不得抛: {mouse.get('open')}")
    if mouse.get("bodyHandled") is not True:
        problems.append(f"点击已展开段落的正文行应执行该段的动作: {mouse.get('bodyHandled')}")
    if mouse.get("shut") != {"height": 3, "handled": [1, 2], "threw": None}:
        problems.append(f"段落收起后只剩标题行可点: {mouse.get('shut')}")
    if mouse.get("hit") != ["text", "para", "para", "para", "text", "para"]:
        problems.append(f"各行的动作张冠李戴: {mouse.get('hit')}")
    if mouse.get("others") != [None, None, None]:
        problems.append(f"右键、滚轮、中键不该触发动作: {mouse.get('others')}")
    if mouse.get("stale") is not None:
        problems.append("换了内容还没渲染时点击不该命中旧行")
    return problems


def check(fold: dict, tickled: bool = True) -> list[str]:
    problems = crashed(fold)
    if problems:
        return problems
    pair = {name: (part["one"], part["two"]) for name, part in fold.items() if isinstance(part, dict) and set(part) == {"one", "two"}}

    def want(name: str, snapshot: dict, count: int, *needles: str) -> None:
        texts = rows(snapshot)
        if snapshot["rows"] != count or not all(any(needle in text for text in texts) for needle in needles):
            problems.append(f"{name} 应为 {count} 行且含 {needles}: {texts}")

    def today(name: str, snapshot: dict, *needles: str) -> None:
        texts = rows(snapshot)
        if len(texts) < 2 or texts[0] != "" or not all(any(needle in text for text in texts) for needle in needles):
            problems.append(f"{name} 应保持今天的单行形态并含 {needles}: {texts}")
        if any(mark in text for text in texts for mark in ("▸", "▾")):
            problems.append(f"{name} 不该出现循环概览或自画的思考: {texts}")

    want("参数流式中的首个工具", fold["streaming"], 2, "$ sleep 4; echo X; exit 5 …")
    want("思考挂接后的单工具循环", fold["firstMessage"], 2, "▸ 思考 ×1 · 工具 ×1 · …")
    want("工具开始执行", fold["running"], 2, "▸ 思考 ×1 · 工具 ×1 · bash 0.0s")
    want("工具结束后等模型", fold["between"], 2, "▸ 思考 ×1 · 工具 ×1 · …")
    want("第二个工具加入后前一行让位", pair["twoTools"][0], 0)
    want("第二个工具接手概览", pair["twoTools"][1], 2, "▸ 思考 ×2 · 工具 ×2 · …")
    want("失败计数", fold["failed"], 2, "… ✗ 1")
    want("文本段封口后的前行", pair["closed"][0], 0)
    want("封口后的概览给总时长", pair["closed"][1], 2, "▸ 思考 ×3 · 工具 ×2 · 1m 2s ✗ 1")
    if not (fold["overviewClickHandled"] or {}).get("handled"):
        problems.append("点击概览行应由 quiet-tui 接管,不能落回 pi 的单工具翻转")
    want("展开后的组首行", pair["opened"][0], 4, "▾ 思考 ×3 · 工具 ×2 · 1m 2s ✗ 1", "▸ 先看目录结构", "$ sleep 4; echo X; exit 5 ✓ 1.2s")
    want("展开后的末行", pair["opened"][1], 5, "▸ 第二步:读文件", "read ~/workspace/x.ts:1-200 ✗ 1.2s", "cat: /none: No such file or directory", "▸ 答案前的最后一段思考")
    want("末行思考段展开", fold["tailOpen"], 6, "▾ 答案前的最后一段思考", "还要再想一句")
    want("末行思考段从正文行收起", fold["tailShut"], 5, "▸ 答案前的最后一段思考")
    want("思考段展开", fold["passageOpen"], 5, "▾ 先看目录结构", "再决定读哪个文件")
    want("思考段从正文行收起", fold["bodyShut"], 4, "▸ 先看目录结构")
    if fold["callAfterPassageExpanded"]["rows"] <= fold["passageOpen"]["rows"]:
        problems.append("已展开段落后的命令行没有动作,这一下应落回 pi 的单工具翻转把工具展开")
    want("思考段收起", fold["passageShut"], 4, "▸ 先看目录结构")
    want("点击头行收起", pair["reclosed"][0], 0)
    want("收起后回到概览", pair["reclosed"][1], 2, "▸ 思考 ×3 · 工具 ×2 · 1m 2s ✗ 1")
    want("全局展开时工具给全文", pair["forcedOpen"][0], 37, "line of output text number 30", "▸ 先看目录结构", "▾ 思考 ×3")
    want("全局展开时思考仍自画", pair["forcedOpen"][1], 7, "Exit code: 1", "▸ 答案前的最后一段思考")
    want("全局展开关掉后回到用户点开的状态", pair["unforced"][0], 4, "▾ 思考 ×3 · 工具 ×2", "▸ 先看目录结构")
    today("显示全部思考时的工具行", pair["thinkingVisible"][0], "$ sleep 4; echo X; exit 5 ✓ 1.2s")
    today("显示全部思考时的失败行", pair["thinkingVisible"][1], "cat: /none: No such file or directory")
    want("重新隐藏思考后回到点开的状态", pair["thinkingHidden"][0], 4, "▾ 思考 ×3 · 工具 ×2", "▸ 先看目录结构")
    today("没有思考的单个工具不折叠", fold["singleTool"], "$ echo hi ✓ 1.2s")
    want("自带渲染器的工具排在后面时概览仍在它前面", pair["opaqueTail"][0], 2, "▸ 工具 ×2")
    want("自带渲染器的工具原样透传", pair["opaqueTail"][1], 4, "custom call row")
    if tickled:
        want("自带渲染器的工具在跑时概览每秒刷新并点名", fold["opaqueRunning"], 2, "▸ 工具 ×2 · todo 3.0s")
    want("展开含透明工具的组", pair["opaqueOpen"][0], 3, "▾ 工具 ×2", "$ echo five ✓ 1.2s")
    today("未执行的调用不并进循环", pair["unexecuted"][0], "$ echo seven ✓ 1.2s")
    today("未执行的调用自己显示错误", pair["unexecuted"][1], "$ echo eight ✗ 1.2s", "Error: boom")
    today("登记表里没有的行", fold["unknown"], "$ echo hi ✓ 1.2s")
    want("长思考默认只给首行", fold["longShut"], 4, "▾ 思考 ×1 · 工具 ×1 · 0.0s", "▸ 第 1 行思考")
    long_open = rows(fold["longOpen"])
    if fold["longOpen"]["rows"] != 44 or long_open[2:4] != ["▾ 第 1 行思考", "第 2 行思考"] or long_open[41:44] != ["第 40 行思考", "…", "$ echo ten ✓ 1.2s"]:
        problems.append(f"长思考展开应给 40 行加一行省略: {long_open[:4]} … {long_open[-3:]}")
    today("扩展刚加载、还没收到 session_start", pair["beforeReload"][0], "$ sleep 4; echo X; exit 5 ✓ 1.2s")
    want("session_start 重建后前行让位", pair["rebuilt"][0], 0)
    want("session_start 重建后的概览", pair["rebuilt"][1], 2, "▸ 思考 ×3 · 工具 ×2 · 1m 2s ✗ 1")
    narrated = fold["narrated"]
    want("文本前的那一组收下文本前的思考", narrated["lead"], 2, "▸ 思考 ×2 · 工具 ×1")
    want("文本后的首个工具不单独成组", narrated["mid"], 0)
    want("文本后的调用与后续调用同组", narrated["tail"], 2, "▸ 思考 ×2 · 工具 ×2")
    want("一条消息里第二段文本各自封口", narrated["fourth"], 2, "▸ 思考 ×1 · 工具 ×1")
    today("两段文本之后的单个工具不折叠", narrated["last"], "$ echo fifteen ✓ 1.2s")
    opened = fold["narratedOpen"]
    want("展开文本后的组", opened["mid"], 3, "▾ 思考 ×2 · 工具 ×2", "write ~/workspace/x.ts ✓ 1.2s")
    want("展开后组内后一个工具带着自己的思考", opened["tail"], 4, "▸ 接着检查一遍", "$ echo thirteen ✓ 1.2s", "▸ 换第二个文件")
    want("展开一组不动另一组", opened["lead"], 2, "▸ 思考 ×2 · 工具 ×1")
    want("文本前的思考挂在它之前最后一个工具下方", fold["narratedLeadOpen"], 5, "▾ 思考 ×2 · 工具 ×1", "▸ 先看一眼现状", "$ echo eleven ✓ 1.2s", "▸ 漏了路径参数")
    across = fold["crossTurn"]
    want("跨轮的回答不改上一轮的组首", across["lead"], 5, "▾ 思考 ×2 · 工具 ×1")
    want("跨轮的回答不改上一轮的组尾", across["tail"], 4, "▸ 换第二个文件")
    today("跨轮的回答前思考不并进上一轮的循环", across["last"], "$ echo fifteen ✓ 1.2s")
    rebuilt = fold["narratedRebuilt"]
    want("重建:文本前的那一组", rebuilt["lead"], 2, "▸ 思考 ×2 · 工具 ×1 · 2.0s")
    want("重建:文本后的首个工具不单独成组", rebuilt["mid"], 0)
    want("重建:文本后的调用与后续调用同组", rebuilt["tail"], 2, "▸ 思考 ×2 · 工具 ×2 · 12.0s")
    want("重建:第二段文本各自封口", rebuilt["fourth"], 2, "▸ 思考 ×1 · 工具 ×1 · 2.0s")
    today("重建:两段文本之后的单个工具不折叠", rebuilt["last"], "$ echo fifteen ✓ 1.2s")
    want("英文提问时概览用英文", fold["english"], 2, "▸ Thinking ×1 · Tools ×1 · …")
    want("设置里强制的语言优先", fold["pinned"], 2, "▸ 思考 ×1 · 工具 ×1 · …")
    want("reload 重建后按分支里的提问语言", fold["englishRebuilt"], 2, "▸ Thinking ×1 · Tools ×1 · 2.0s")
    if any(fold["wholeBranchReads"]):
        problems.append(f"session_start 重建只该读压缩后的窗口(buildContextEntries),却读了 {sum(fold['wholeBranchReads'])} 次整条分支——冷条目会被整份读回内存")
    if fold["labels"] != ["", ""]:
        problems.append(f"session_start 时应把隐藏思考的标签设空(pi 在 reload 和会话切换前会恢复默认;ctx 只在事件处理器的第二个参数里): {fold['labels']}")
    if not fold["piPremise"]["blank"] < fold["piPremise"]["labelled"]:
        problems.append(f"pi 1.7.0 的前提变了:标签为空时隐藏的思考段应不占行: {fold['piPremise']}")
    for name, label in (("swept", "reload 重建后"), ("longSwept", "40 行思考展开后")):
        if fold[name]["threw"] is not None:
            problems.append(f"{label}在真实组件上点遍每一行时抛了异常(真机上会把 pi 带崩): {fold[name]['threw']}")
    return problems


def lint() -> list[str]:
    return check(drive("fold", {})["fold"]) + check_mouse(drive("pure", {})["pure"]["mouse"])


if __name__ == "__main__":
    if shutil.which("node") is None or pi_package_root() is None:
        print(f"{NAME}: skip(无 node 或无已安装的 pi)")
        sys.exit(0)
    try:
        found = lint()
    except (LookupError, RuntimeError, json.JSONDecodeError, KeyError, IndexError, subprocess.TimeoutExpired) as error:
        print(f"{NAME}: 执行失败: {error}")
        sys.exit(1)
    for item in found:
        print(f"{NAME}: {item}")
    print(f"{NAME}: ok(思考+工具循环折成一行,点击展开;文本是分界、同一段只封口一次;每秒刷新运行时长;鼠标点遍每一行都命中所属行、不抛)" if not found else "")
    sys.exit(1 if found else 0)
