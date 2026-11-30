import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
DRIVER = REPO / "tests" / "quiet_tui_driver.mjs"


def pure() -> dict:
    if shutil.which("node") is None:
        pytest.skip("无 node")
    result = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", str(DRIVER), "pure"],
        capture_output=True,
        text=True,
        cwd=REPO,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr[-800:]
    return json.loads(result.stdout)["pure"]


def test_sanitize_strips_sequences_and_folds_whitespace():
    assert pure()["sanitize"] == ["ab c defg", "x y"]


def test_compact_args_quotes_blank_bearing_strings_and_caps_values():
    compact = pure()["compact"]
    assert compact[0] == 'cmd="sleep 4; echo X" name=bg-e2e'
    assert compact[1].startswith('nested={"a":1} list=[1,2] long=' + "x" * 59 + "…")
    assert compact[2:] == ["scalar", '[1,"a b"]']


def test_format_duration_boundaries():
    assert pure()["duration"] == ["0.0s", "1.2s", "59.9s", "1m 0s", "1m 0s", "1m 30s", "1h 0m", "1h 0m", "2h 0m", "2h 1m"]


def test_takes_over_builtins_mcp_and_rendererless_tools_only():
    assert pure()["takesOver"] == [
        ["bash", True],
        ["codemode", True],
        ["mcp__x__y", True],
        ["task_create", True],
        ["task_create", True],
        ["Agent", False],
        ["custom", False],
        ["custom", False],
    ]


def test_labels():
    assert pure()["mcp"] == "docs/search"
    assert pure()["path"] == "~/x/y"


def test_builtin_roster():
    assert pure()["builtins"] == ["bash", "powershell", "read", "edit", "write", "grep", "find", "ls", "codemode"]


def test_script_summary_skips_the_options_line_and_blank_rows():
    assert pure()["script"] == [["const a = 1;", "  const b = 2;"], ["body"], [], ["{ not code"], []]


def test_nested_call_progress_names_the_latest_call_and_counts_failures():
    assert pure()["progress"] == [
        "",
        "1 call · … read",
        "2 calls · ✗ grep 1.2s · 1 failed",
        "1 call · ⊘ write",
        "2 calls · … ?",
        "1 call · ✓ models.classify 1m 5s",
    ]


def test_codemode_failure_drops_the_script_headers():
    assert pure()["failure"] == ["TypeError: rows is not iterable", 'Invalid options: unknown key "foo"', "", ""]


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, REPO / "lints" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_loop_passages_are_trimmed_capped_and_typed():
    assert pure()["loop"]["passage"] == ["先想一步\n再想一步", 4001, ""]


def test_loop_overview_counts_thoughts_tools_failures_and_span():
    loop = pure()["loop"]
    assert loop["counts"] == [3, 1, True, 62000]
    assert loop["overview"] == ["▸ 思考 ×3 · 工具 ×2 · 1m 2s ✗ 1", "▾ Thinking ×3 · Tools ×2 · 1m 2s ✗ 1"]
    assert loop["live"] == ["▸ 工具 ×1 · …", "▸ Tools ×1 · bash 1.5s"]


def test_script_votes_and_pinned_language():
    out = pure()
    assert out["votes"] == [{"han": 5, "latin": 6}, {"han": 9, "latin": 0}, {"han": 0, "latin": 0}, {"han": 0, "latin": 0}]
    assert out["pinned"] == ["en", "zh", None, None]


def test_rendered_row_maps_every_rendered_line_to_its_row_and_never_throws():
    assert pure()["mouse"] == {
        "open": {"height": 4, "handled": [1, 2, 3], "threw": None},
        "bodyHandled": True,
        "shut": {"height": 3, "handled": [1, 2], "threw": None},
        "hit": ["text", "para", "para", "para", "text", "para"],
        "others": [None, None, None],
        "stale": None,
    }


class TestLoopFold:
    def fold(self, spec: dict) -> dict:
        if shutil.which("node") is None:
            pytest.skip("无 node")
        mod = load("quiet_tui_loop_fold")
        if mod.pi_package_root() is None:
            pytest.skip("无已安装的 pi")
        return mod.drive("fold", spec)

    def test_replay_folds_the_loop_and_unfolds_on_click(self) -> None:
        assert load("quiet_tui_loop_fold").check(self.fold({})["fold"]) == []

    def test_each_regression_flagged(self, tmp_path) -> None:
        mod = load("quiet_tui_loop_fold")
        if shutil.which("node") is None or mod.pi_package_root() is None:
            pytest.skip("无 node 或无已安装的 pi")
        source = (REPO / "extensions" / "quiet-tui.ts").read_text()

        def mutated(before: str, after: str) -> str:
            assert source.count(before) == 1, f"锚点不唯一: {before!r}"
            return source.replace(before, after)

        head = "\t\trow.act();\n\t\treturn { handled: true };"
        cases = [
            ("click-ignored", mutated(head, "\t\treturn { handled: true };"), ["展开后的组首行"]),
            ("never-closed", mutated("\t\tloop.closed = true;\n\t\tthis.recent = loop;", "\t\tthis.recent = loop;"), ["封口后的概览给总时长"]),
            ("folds-solo", mutated("return loop.steps.length + countThoughts(loop) >= 2;", "return loop.steps.length + countThoughts(loop) >= 1;"), ["没有思考的单个工具不折叠"]),
            ("label-kept", mutated('\t\tctx?.ui?.setHiddenThinkingLabel?.("");\n', ""), ["应把隐藏思考的标签设空"]),
            ("unexecuted-kept", mutated('if (stopReason === "error" || stopReason === "aborted") {', "if (stopReason === null) {"), ["未执行的调用不并进循环"]),
            ("tail-dropped", mutated("open?.steps.at(-1)?.below.push(...pending.map(toPassage));", ""), ["封口后的概览给总时长"]),
            ("streamed-tail-blind", mutated("\t\t\t\tthis.touch(touched, open);\n", ""), ["封口后的概览给总时长"]),
            ("re-seal", mutated("\t\tif (this.sealed.has(block)) return undefined;\n", ""), ["文本后的调用与后续调用同组"]),
            ("sealed-blind", mutated("return this.sealed.get(block) ?? this.seal(block) ?? this.recent;", "return this.seal(block) ?? this.recent;"), ["文本后的调用与后续调用同组", "一条消息里第二段文本各自封口"]),
            ("words-shared", mutated('en: { thoughts: "Thinking", tools: "Tools" }', 'en: { thoughts: "思考", tools: "工具" }'), ["英文提问时概览用英文", "reload 重建后按分支里的提问语言"]),
            ("votes-blind", mutated('return this.pinned() ?? (this.votes.han > this.votes.latin ? "zh" : "en");', 'return this.pinned() ?? "zh";'), ["英文提问时概览用英文"]),
            ("adopt-cross-turn", mutated("\t\tconst loop = this.close();\n\t\tthis.recent = undefined;\n", "\t\tconst loop = this.close();\n"), ["跨轮的回答前思考不并进上一轮的循环"]),
            ("reload-blind", mutated("\t\tthis.messageAt = undefined;\n\t\tfor (const invalidate of waiting) invalidate();", "\t\tthis.messageAt = undefined;"), ["session_start 重建后的概览"]),
            ("whole-branch", mutated("log.rebuild(ctx?.sessionManager?.buildContextEntries?.() ?? []);", "log.rebuild(ctx?.sessionManager?.getBranch?.() ?? []);"), ["session_start 重建只该读压缩后的窗口"]),
            ("seconds-frozen", mutated("log.lastOwned(log.currentLoop())?.invalidate?.();\n", ""), ["自带渲染器的工具在跑时概览每秒刷新并点名"]),
            ("hit-inverted", mutated("\t\t\thit.push(index);\n", "\t\t\thit.push(output.length - 1);\n"), ["思考段从正文行收起", "末行思考段从正文行收起"]),
        ]
        sources = {}
        for name, text, _ in cases:
            assert text != source, f"变异没有生效: {name}"
            target = tmp_path / f"{name}.ts"
            target.write_text(text)
            sources[name] = str(target)
        prompt = {name: path for name, path in sources.items() if name != "seconds-frozen"}
        variants = self.fold({"sources": prompt, "tickWait": 0})["variants"]
        variants.update(self.fold({"sources": {"seconds-frozen": sources["seconds-frozen"]}})["variants"])
        for name, _, expected in cases:
            found = [item for problem in mod.check(variants[name], tickled=name == "seconds-frozen") for item in expected if item in problem]
            assert sorted(set(found)) == sorted(set(expected)), f"{name}: 应报 {expected},实际 {mod.check(variants[name], tickled=name == 'seconds-frozen')}"

    def test_mouse_hit_table_and_guard_flagged(self, tmp_path) -> None:
        mod = load("quiet_tui_loop_fold")
        if shutil.which("node") is None:
            pytest.skip("无 node")
        source = (REPO / "extensions" / "quiet-tui.ts").read_text()

        def mutated(before: str, after: str) -> str:
            assert source.count(before) == 1, f"锚点不唯一: {before!r}"
            return source.replace(before, after)

        cases = [
            ("hit-inverted", mutated("\t\t\thit.push(index);\n", "\t\t\thit.push(output.length - 1);\n"), ["每一条输出行都应命中", "点击已展开段落的正文行应执行该段的动作", "各行的动作张冠李戴"]),
            ("guard-dropped", mutated('if (!row || typeof row === "string" || !row.act) return undefined;', 'if (typeof row === "string" || !row.act) return undefined;'), ["越界与负数不得抛"]),
        ]
        sources = {}
        for name, text, _ in cases:
            assert text != source, f"变异没有生效: {name}"
            target = tmp_path / f"{name}.ts"
            target.write_text(text)
            sources[name] = str(target)
        variants = mod.drive("pure-variants", {"sources": sources})["variants"]
        for name, _, expected in cases:
            found = [item for problem in mod.check_mouse(variants[name]["mouse"]) for item in expected if item in problem]
            assert sorted(set(found)) == sorted(set(expected)), f"{name}: 应报 {expected},实际 {mod.check_mouse(variants[name]['mouse'])}"
