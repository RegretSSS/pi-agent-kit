import importlib.util
import re
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, REPO / "lints" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=True,
    ).stdout


def make_repo(tmp: Path) -> Path:
    repo = tmp / "repo"
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "user.email", "t@t")
    git(repo, "config", "user.name", "t")
    (repo / "f.txt").write_text("x")
    git(repo, "add", "f.txt")
    git(repo, "commit", "-q", "-m", "init")
    return repo


class TestCommitMustClearGitStatus:
    def test_clean_and_staged_only_pass(self, tmp_path) -> None:
        mod = load("commit_must_clear_git_status")
        repo = make_repo(tmp_path)
        assert mod.lint(repo) == []
        (repo / "f.txt").write_text("y")
        git(repo, "add", "f.txt")
        assert mod.lint(repo) == []

    def test_unstaged_and_untracked_fail(self, tmp_path) -> None:
        mod = load("commit_must_clear_git_status")
        repo = make_repo(tmp_path)
        (repo / "f.txt").write_text("y")
        assert "工作树未收干净" in mod.lint(repo)[0]
        (repo / "f.txt").write_text("x")
        (repo / "new.txt").write_text("z")
        assert "工作树未收干净" in mod.lint(repo)[0]


class TestNoSecrets:
    def test_clean_tree_passes(self, tmp_path) -> None:
        mod = load("no_secrets")
        assert mod.lint(REPO) == []

    def test_detects_each_shape(self, tmp_path) -> None:
        mod = load("no_secrets")
        samples = {
            "a.md": "key=" + "sk-" + "abcdefghij01234567",
            "b.md": "tok=" + "ghp_" + "a" * 32,
            "c.md": "tok=" + "github_pat_" + "A" * 22,
            "d.md": "aws=" + "AKIA" + "IOSFODNN7EXAMPLE",
            "e.md": "slack=" + "xoxb-" + "1" * 24,
            "f.md": "v=" + "zai-" + "server-abcdefgh1234",
            "g.md": "k=" + "bd8aa8d296114e6391019b41da22d119" + "." + "Wjsb9i14oI7DxQ",
        }
        for name, text in samples.items():
            (tmp_path / name).write_text(text)
        problems = mod.lint(tmp_path)
        assert len(problems) == len(samples)

    def test_lint_definition_file_exempt(self, tmp_path) -> None:
        mod = load("no_secrets")
        exempt = tmp_path / "lints"
        exempt.mkdir()
        (exempt / "no_secrets.py").write_text("key=" + "sk-" + "abcdefghij01234567")
        assert mod.lint(tmp_path) == []


class TestZeroComments:
    def test_repo_sources_pass(self) -> None:
        mod = load("zero_comments")
        assert mod.lint(REPO) == []

    def test_flags_each_language(self, tmp_path) -> None:
        mod = load("zero_comments")
        (tmp_path / "a.py").write_text("x = 1\n# note\n")
        (tmp_path / "b.sh").write_text("#!/usr/bin/env bash\n# note\ntrue\n")
        (tmp_path / "c.ts").write_text("const u = 'https://x.dev/a';\n// note\n")
        (tmp_path / "d.ts").write_text("const y = 1;\n/* block */\n")
        found = mod.lint(tmp_path)
        assert len(found) == 4

    def test_shebang_and_url_pass(self, tmp_path) -> None:
        mod = load("zero_comments")
        (tmp_path / "a.sh").write_text("#!/usr/bin/env bash\ntrue\n")
        (tmp_path / "b.ts").write_text("const u = 'https://x.dev/a';\n")
        assert mod.lint(tmp_path) == []

    def test_a_template_a_string_and_a_regular_expression_are_not_comments(self, tmp_path) -> None:
        mod = load("zero_comments")
        (tmp_path / "a.ts").write_text(
            'const empty = "//";\n'
            r"const RELATIVE = /^\.\//;" + "\n"
            "const summary = `## Goal\n"
            "## Constraints & Preferences\n"
            "### Done\n"
            "#3 a.pdf, page 2\n"
            "`;\n"
            "const shell = `if [ -d ${dir} ]; then\n"
            "  # the folder's own part stands for it\n"
            "fi`;\n"
            "const half = (a + b) / 2;\n"
            "const step = a++ / 2;\n"
            "const whole = total / 2;\n"
        )
        (tmp_path / "b.sh").write_text("#!/usr/bin/env bash\n# a note\ntrue\n")
        (tmp_path / "c.ts").write_text("const x = 1; // a note\n/* one\n   two */\n")
        found = mod.lint(tmp_path)
        assert [line.rsplit(":", 2)[1] for line in found] == ["2", "1", "2", "3"]

    def test_the_notice_that_opens_a_file_stays_and_no_other_comment_does(self, tmp_path) -> None:
        mod = load("zero_comments")
        notice = ["Copyright 2026 Example", "", 'Licensed under the Apache License, Version 2.0 (the "License");']
        (tmp_path / "a.py").write_text("#!/usr/bin/env python3\n" + "".join("# " + line + "\n" for line in notice) + "import os\n# a note\n")
        (tmp_path / "b.ts").write_text("".join("// " + line + "\n" for line in notice) + "export const x = 1;\n// a note\n")
        (tmp_path / "c.py").write_text("import os\n# Copyright 2026 Example\n# a note\n")
        (tmp_path / "d.ts").write_text("export const x = 1;\n// Copyright 2026 Example\n// a note\n")
        (tmp_path / "e.py").write_text("# Copyright 2026 Example\n\nimport os\n# a note\n")
        found = mod.lint(tmp_path)
        assert [line.rsplit(":", 2)[1] for line in found] == ["6", "5", "2", "3", "2", "3", "4"]

    def test_the_first_line_an_interpolation_and_what_follows_a_statement_head_are_read_as_code(self, tmp_path) -> None:
        mod = load("zero_comments")
        (tmp_path / "a.py").write_text("# a note\nimport os\n")
        (tmp_path / "b.sh").write_text("# a note\ntrue\n")
        (tmp_path / "c.ts").write_text(
            "const a = `x${b /* one */}y`;\n"
            "const d = `x${e // two\n"
            "}y`;\n"
            "if (f) /[`]/g.test(h);\n"
            "// three\n"
        )
        found = mod.lint(tmp_path)
        assert [line.rsplit(":", 2)[1] for line in found] == ["1", "1", "1", "2", "5"]

    def test_what_stands_inside_an_interpolation_is_not_taken_for_a_comment(self, tmp_path) -> None:
        mod = load("zero_comments")
        (tmp_path / "a.ts").write_text(
            "const a = `x${b === \"//\" ? `y${c}` : `${d / 2}`}z`;\n"
            "const e = `${{ one: `${f}` }}`;\n"
            "const g = while_(``) / 2;\n"
        )
        assert mod.lint(tmp_path) == []


class TestAgentsmdIndexConsistency:
    def test_absent_dir_passes(self, tmp_path) -> None:
        mod = load("agentsmd_index_consistency")
        assert mod.lint(tmp_path / "nope") == []

    def test_consistent_dir_passes(self, tmp_path) -> None:
        mod = load("agentsmd_index_consistency")
        (tmp_path / "aliyun.md").write_text("---\nname: aliyun\n---\nbody")
        (tmp_path / "MEMORY.md").write_text("# Memory Index\n\n- [aliyun](aliyun.md) — hook\n")
        assert mod.lint(tmp_path) == []

    def test_both_directions_flagged(self, tmp_path) -> None:
        mod = load("agentsmd_index_consistency")
        (tmp_path / "orphan.md").write_text("body")
        (tmp_path / "MEMORY.md").write_text("# Memory Index\n\n- [ghost](ghost.md) — hook\n")
        problems = "\n".join(mod.lint(tmp_path))
        assert "缺索引行 orphan.md" in problems
        assert "指向不存在的文件 ghost.md" in problems


def missing_verdicts(output: str) -> list[str]:
    found = []
    name, verdicts = None, []
    for line in output.splitlines():
        if line.startswith("== "):
            if name is not None and not verdicts:
                found.append(name)
            name, verdicts = line[3:], []
        elif name is not None and (line.startswith(f"{name}: ok") or line.startswith(f"{name}: skip")):
            verdicts.append(line)
    if name is not None and not verdicts:
        found.append(name)
    return found


def test_missing_verdicts_spots_a_silent_rule() -> None:
    assert missing_verdicts("== alpha\nalpha: ok\n== silent\n== beta\nbeta: note\nbeta: skip(无 pi)\n") == ["silent"]
    assert missing_verdicts("== a\na: ok(说明)\n\n== b\nb: ok\n") == []


def test_run_lints_green(tmp_path) -> None:
    clean_repo = make_repo(tmp_path)
    env = {
        "PATH": "/usr/bin:/bin:/usr/local/bin",
        "HOME": str(tmp_path / "home"),
        "COMMIT_MUST_CLEAR_REPO": str(clean_repo),
        "AGENTS_MEMORY_DIR": str(tmp_path / "no-memory"),
    }
    result = subprocess.run(
        [str(REPO / "scripts" / "run-lints.sh")],
        capture_output=True,
        text=True,
        env=env,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    silent = missing_verdicts(result.stdout)
    assert silent == [], f"这些 lint 通过时没有结论行,静默通过与静默失效分不清: {silent}"


def test_foreign_owned_extension_absent_from_repo():
    lint = load("foreign_owned_extensions_absent")
    assert lint.find_foreign_owned(REPO / "extensions") == []


def test_foreign_owned_extension_copy_is_flagged(tmp_path) -> None:
    lint = load("foreign_owned_extensions_absent")
    (tmp_path / "a2a-inbox.ts").write_text("export default function () {}\n")
    problems = lint.find_foreign_owned(tmp_path)
    assert len(problems) == 1
    assert problems[0].startswith("a2a-inbox.ts 归 ")


class TestNoLongSleep:
    def test_repo_source_passes(self) -> None:
        mod = load("no_long_sleep")
        assert mod.lint(REPO) == []

    def test_missing_file_flagged(self, tmp_path) -> None:
        mod = load("no_long_sleep")
        assert "不存在" in mod.lint(tmp_path)[0]

    def test_each_structural_loss_flagged(self, tmp_path) -> None:
        mod = load("no_long_sleep")
        source = (REPO / "extensions" / "no-long-sleep.ts").read_text()
        reset = re.search(r"^\s*\w+\.lastIndex = 0;\s*$", source, re.MULTILINE)
        broken = tmp_path / "extensions"
        broken.mkdir()
        (broken / "no-long-sleep.ts").write_text(
            source.replace('event.toolName !== "bash"', "false").replace(reset.group(0), "").replace("task_create", "等待")
        )
        problems = "\n".join(mod.lint(tmp_path))
        assert "未限定 toolName==bash" in problems
        assert "lastIndex" in problems
        assert "task_create" in problems


class TestReadmeExtensionsMatchDir:
    def test_repo_readme_passes(self) -> None:
        mod = load("readme_extensions_match_dir")
        assert mod.lint(REPO) == []

    def test_both_directions_flagged(self, tmp_path) -> None:
        mod = load("readme_extensions_match_dir")
        (tmp_path / "extensions").mkdir()
        (tmp_path / "extensions" / "a.ts").write_text("")
        (tmp_path / "README.md").write_text("```\nextensions/   pi 扩展(b / c)\n```\n")
        problems = "\n".join(mod.lint(tmp_path))
        assert "名单缺 a" in problems
        assert "名单多了 b" in problems
        assert "名单多了 c" in problems

    def test_missing_listing_line_flagged(self, tmp_path) -> None:
        mod = load("readme_extensions_match_dir")
        (tmp_path / "README.md").write_text("# 没有结构节\n")
        assert "缺" in mod.lint(tmp_path)[0]


WRONG_RENDERER = """import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";
export default function (pi: ExtensionAPI) {
	pi.registerTool({
		name: "x",
		label: "x",
		description: "x",
		parameters: {},
		execute: () => ({ content: [] }),
		renderResult(result, theme) {
			return theme.fg("error", String(result.details));
		},
	});
}
"""


class TestExtensionTypesCheck:
    def available(self) -> bool:
        mod = load("extension_types_check")
        return (mod.ROOT / "node_modules" / "typescript" / "bin" / "tsc").exists() and mod.sdk_root() is not None

    def test_repo_extensions_clean(self) -> None:
        mod = load("extension_types_check")
        if not self.available():
            pytest.skip("仓内未装 typescript 或默认路径下无 pi")
        assert mod.check(REPO) == []

    def test_wrong_renderer_signature_flagged(self, tmp_path) -> None:
        mod = load("extension_types_check")
        if not self.available():
            pytest.skip("仓内未装 typescript 或默认路径下无 pi")
        (tmp_path / "extensions").mkdir()
        (tmp_path / "extensions" / "bad.ts").write_text(WRONG_RENDERER)
        problems = mod.check(tmp_path)
        assert problems and all("bad.ts" in line for line in problems), problems
        assert any("ToolRenderResultOptions" in line for line in problems), problems


class TestRealSessionTmpdirIsolated:
    def test_repo_sources_pass(self) -> None:
        mod = load("real_session_tmpdir_isolated")
        assert mod.unisolated(REPO) == []

    def test_each_starting_point_needs_tmpdir(self, tmp_path) -> None:
        mod = load("real_session_tmpdir_isolated")
        (tmp_path / "lints").mkdir()
        (tmp_path / "lints" / "a.py").write_text('result = subprocess.run([pi], env={**os.environ, "PI_CODING_AGENT_DIR": str(agent)})\n')
        (tmp_path / "lints" / "b.py").write_text('DRIVER = REPO / "tests" / "pi_guard_driver.mjs"\nsubprocess.run([DRIVER])\n')
        (tmp_path / "lints" / "c.py").write_text('subprocess.run([pi], env={**os.environ, "TMPDIR": scratch})\n')
        (tmp_path / "lints" / "d.py").write_text('DRIVER = REPO / "tests" / "pi_guard_driver.mjs"\nsource = DRIVER.read_text()\n')
        problems = mod.unisolated(tmp_path)
        assert [problem.split(" ")[0] for problem in problems] == ["lints/a.py", "lints/b.py"]


class TestTodoOpsNotSnapshots:
    def test_repo_source_passes(self) -> None:
        mod = load("todo_ops_not_snapshots")
        assert mod.lint(REPO) == []

    def test_each_regression_flagged(self) -> None:
        mod = load("todo_ops_not_snapshots")
        source = (REPO / "extensions" / "todo.ts").read_text()
        snapshot = source.replace("pi.appendEntry(TODO_OP_ENTRY, entry)", 'pi.appendEntry("todo-state", state)')
        assert [v.split("——")[0] for v in mod.violations(snapshot)] == ['appendEntry 写的是 "todo-state" 而不是逐操作增量 TODO_OP_ENTRY']
        blind = source.replace("entry.customType === LEGACY_SNAPSHOT_ENTRY", "false")
        assert [v.split("——")[0] for v in mod.violations(blind)] == ["reconstructTodos 不再识别旧的全量快照条目(LEGACY_SNAPSHOT_ENTRY)"]
        split = source.replace("{ ...op, settled: settleInfo(dropped) }", "op")
        assert [v.split("——")[0] for v in mod.violations(split)] == ["沉降没有并进触发它的那条操作"]
        eager = re.sub(r"\n\t+state = applyOp\(state, entry\);", "", source).replace(
            "const entry = withSettle(state, op);", 'const entry = withSettle(state, op);\n\t\t\t\tstate = applyOp(state, entry);'
        )
        assert [v.split("——")[0] for v in mod.violations(eager)] == ["内存状态先于落盘更新"]


class TestGithooksSkipIsLoud:
    def deployed(self):
        mod = load("githooks_skip_is_loud")
        if not (mod.HOOKS_DIR / "pre-commit").is_file() or mod.missing_tools():
            pytest.skip(f"没有可测的部署钩子或环境缺件: {mod.HOOKS_DIR}")
        return mod

    def verdicts(self, mod, tmp_path, name: str, pre: str, post: str | None, only: list[str]) -> list[str]:
        target = tmp_path / name
        target.mkdir()
        (target / "pre-commit").write_text(pre)
        if post is not None:
            (target / "post-commit").write_text(post)
            (target / "post-commit").chmod(0o755)
        (target / "pre-commit").chmod(0o755)
        return [item.split("——")[0] for item in mod.lint(target, only=only)]

    def test_absent_hooks_dir_passes(self, tmp_path) -> None:
        mod = load("githooks_skip_is_loud")
        assert mod.lint(tmp_path / "nope") == []

    def test_outer_git_environment_does_not_leak(self, tmp_path, monkeypatch) -> None:
        mod = self.deployed()
        monkeypatch.setenv("GIT_CONFIG_PARAMETERS", "'core.hooksPath'='/nowhere'")
        monkeypatch.setenv("GIT_INDEX_FILE", ".git/index")
        assert mod.lint(mod.HOOKS_DIR, only=["failing_tests_block"]) == []

    def test_each_regression_flagged(self, tmp_path) -> None:
        mod = self.deployed()
        pre = (mod.HOOKS_DIR / "pre-commit").read_text()
        post = (mod.HOOKS_DIR / "post-commit").read_text()
        prefix = f"{mod.NAME}: "

        def mutated(before: str, after: str) -> str:
            assert after != before, "变异没有生效:钩子的写法变了,测试里的替换串要跟着改"
            return after

        low = ["low_memory_blocks_unless_declared"]
        no_tests = ["repo_without_tests_commits_with_banner"]
        no_py = ["no_py_change_gets_one_line_note"]
        stale = ["stale_reason_file_is_not_misattributed"]
        secrets = ["secrets_check_survives_huge_staged_list"]
        cases = [
            ("silent-memory", mutated(pre, re.sub(r'  echo "blocked: 内存不足.*?\n  exit 1\n', "  exit 0\n", pre, flags=re.DOTALL)), post, low, ["内存不足且未声明"] * 2),
            ("traceless", mutated(pre, pre.replace("  printf '%s\\n%s\\n' \"$1\" \"$2\" > \"$reason_file\"\n", "")), post, low, ["内存不足且已声明"] * 2),
            ("no-post", pre, None, no_tests, ["post-commit 不存在"]),
            ("headerless", pre, mutated(post, re.sub(r'echo "#+ 提交 [^\n]*\n', "", post)), low, ["内存不足且已声明"] * 2),
            ("keeps-file", pre, mutated(post, post.replace('rm -f "$reason_file"\n', "")), low, ["内存不足且已声明"] * 2),
            (
                "piped-grep",
                mutated(pre, pre.replace("grep -qE '(^|/)\\.env$|\\.(pem|key)$' <<<\"$staged\"", 'printf \'%s\' "$staged" | grep -qE \'(^|/)\\.env$|\\.(pem|key)$\'')),
                post,
                secrets,
                ["约 2MB 的暂存清单里藏着 .env"],
            ),
            ("py-blind", mutated(pre, pre.replace("if ! grep -qE '\\.py$' <<<\"$staged\"; then", "if grep -qE '\\.py$' <<<\"$staged\"; then")), post, no_py + no_tests, ["暂存区没有 .py", "仓里没有测试"]),
            ("na-as-warn", mutated(pre, pre.replace('skip_tests na "无 .py 变更"', 'skip_tests warn "无 .py 变更"')), post, no_py, ["暂存区没有 .py"]),
            ("exit-five-blocks", mutated(pre, pre.replace('if [ "$code" -eq 5 ]; then', 'if [ "$code" -eq 55 ]; then')), post, no_tests, ["仓里没有测试"]),
            ("stale-blind", mutated(pre, pre.replace('rm -f "$reason_file"\n', "")), post, stale, ["上一次中断留下的原因文件"]),
            ("renamed-reading", mutated(pre, pre.replace("avail_mb=", "avail=")), post, no_tests, ["pre-commit 里读内存的两行(avail_mb=…／big_python=…)认不出来了,lint 注入不了读数"]),
        ]
        for name, hook_pre, hook_post, only, expected in cases:
            assert self.verdicts(mod, tmp_path, name, hook_pre, hook_post, only) == [prefix + item for item in expected], name


class TestCommitMsgGuardLive:
    def test_effective_hook_replays_messages(self, tmp_path) -> None:
        mod = load("commit_msg_guard_live")
        hook = tmp_path / "commit-msg"
        hook.write_text('#!/usr/bin/env bash\nif grep -qiE "co-authored-by:[^<]*claude" "$1"; then exit 1; fi\n')
        hook.chmod(0o755)
        assert [mod.exits(hook, message) == 0 for message in mod.REJECTED[:2]] == [False, False]
        assert all(mod.exits(hook, message) == 0 for message in mod.ACCEPTED)

    def test_blind_hook_flagged(self, tmp_path, monkeypatch) -> None:
        mod = load("commit_msg_guard_live")
        monkeypatch.setattr(mod, "ROOT", tmp_path)
        monkeypatch.setattr(mod, "LOCAL", tmp_path / ".git" / "hooks" / "commit-msg")
        blind = tmp_path / "blind"
        blind.mkdir()
        (blind / "commit-msg").write_text("#!/usr/bin/env bash\nexit 0\n")
        (blind / "commit-msg").chmod(0o755)
        monkeypatch.setattr(mod, "effective_dir", lambda: blind)
        assert mod.main() == 1

    def test_shadowed_local_hook_flagged(self, tmp_path, monkeypatch) -> None:
        mod = load("commit_msg_guard_live")
        monkeypatch.setattr(mod, "ROOT", tmp_path)
        local = tmp_path / ".git" / "hooks" / "commit-msg"
        local.parent.mkdir(parents=True)
        local.write_text("#!/usr/bin/env bash\nexit 1\n")
        local.chmod(0o755)
        monkeypatch.setattr(mod, "LOCAL", local)
        monkeypatch.setattr(mod, "effective_dir", lambda: tmp_path / "empty")
        assert mod.main() == 1


class TestTaskPruneCommitsViaTurnEndDrafts:
    def test_repo_source_passes(self) -> None:
        mod = load("task_prune_commits_via_turn_end_drafts")
        assert mod.violations((REPO / "extensions" / "task-prune.ts").read_text()) == []

    def test_each_regression_flagged(self) -> None:
        mod = load("task_prune_commits_via_turn_end_drafts")
        source = (REPO / "extensions" / "task-prune.ts").read_text()
        head = "return { entries: [...event.entries, "
        assert [v.split("——")[0] for v in mod.violations(source.replace(head, "return { entries: ["))] == ["turn_end 没有带回 event.entries"]
        assert [v.split("——")[0] for v in mod.violations(source.replace("evaluation.text)] };", "evaluation.text)], continue: true };"))] == ["turn_end 返回 continue"]
        assert [v.split("——")[0] for v in mod.violations(source.replace("if (!policy.enabled || compacting) return;", "if (!policy.enabled) return;"))] == ["turn_end 未经 compacting 闸"]
        direct = source.replace("return { entries: [...event.entries, ...draftsFor(evaluation.record, last, rolled, evaluation.text)] };", 'for (const draft of draftsFor(evaluation.record, last, rolled, evaluation.text)) if (draft.type === "context_edit") ctx.sessionManager.appendContextEdit(draft.targetId, draft.replacement);')
        assert [v.split("——")[0] for v in mod.violations(direct)] == ["turn_end 没有带回 event.entries", "直接调了 appendContextEdit("]
        stray = source.replace('pi.on("session_shutdown", async () => publishPresence(token, false));', 'pi.on("session_shutdown", async () => {\n\t\tpublishPresence(token, false);\n\t\treturn { entries: [] };\n\t});')
        assert [v.split("——")[0] for v in mod.violations(stray)] == ["session_shutdown 处理器也在写 boundary 条目"]


class TestTaskPrunePresenceLifecycle:
    def test_repo_source_passes(self) -> None:
        mod = load("task_prune_presence_lifecycle")
        assert mod.violations((REPO / "extensions" / "task-prune.ts").read_text(), (REPO / "extensions" / "todo.ts").read_text()) == []

    def test_each_regression_flagged(self) -> None:
        mod = load("task_prune_presence_lifecycle")
        prune = (REPO / "extensions" / "task-prune.ts").read_text()
        todo = (REPO / "extensions" / "todo.ts").read_text()
        late = prune.replace("\n\tpublishPresence(token, true);\n", "").replace('pi.on("session_start", async (_event, ctx) => rebuild(ctx));', 'pi.on("session_start", async (_event, ctx) => {\n\t\tpublishPresence(token, true);\n\t\trebuild(ctx);\n\t});')
        assert late != prune and [v.split("——")[0] for v in mod.violations(late, todo)] == ["在场信号没有在工厂函数体顶层发布"]
        stuck = prune.replace('pi.on("session_shutdown", async () => publishPresence(token, false));', "")
        assert [v.split("——")[0] for v in mod.violations(stuck, todo)] == ["session_shutdown 没有撤回在场信号"]
        always = todo.replace("doneRequirement(completionPolicy(pi.getSettings?.()), taskPrunePresent())", "true")
        assert [v.split("——")[0] for v in mod.violations(prune, always)] == ["todo 的 done 没有按「在场才要求 completion」判"]
        ungated = todo.replace("if (required && !given) return fail(", "if (false) return fail(")
        assert [v.split("——")[0] for v in mod.violations(prune, ungated)] == ["finish 里缺「要求了却没给 completion 就拒收」的闸"]


class TestTaskPruneBehavioralReplays:
    def test_repo_source_passes(self) -> None:
        assert load("task_prune_evaluation_always_recorded").problems() == []
        assert load("task_prune_carried_anchor_not_held").problems() == []
        assert load("task_prune_skips_cold_history").problems() == []
        assert load("task_prune_prunes_kept_tail").problems() == []
        assert load("task_prune_chain_keeps_every_member").problems() == []


class TestSkillVotesReadSchemaFields:
    FIXED = """```js
const REFUTATION = { type: 'object', properties: { refuted: { type: 'boolean' }, why: { type: 'string' } }, required: ['refuted'] }
const votes = await parallel(items.map((it) => agent(`Refute ${it.id}`, { schema: REFUTATION })))
const survives = votes.filter(Boolean).filter((v) => v.refuted === false).length >= 2
```"""

    def flagged(self, tmp_path, code: str) -> list[str]:
        mod = load("skill_votes_read_schema_fields")
        (tmp_path / "skills" / "demo").mkdir(parents=True)
        (tmp_path / "skills" / "demo" / "SKILL.md").write_text(code, encoding="utf8")
        return mod.lint(tmp_path)

    def test_declared_field_passes_and_item_callbacks_are_not_votes(self, tmp_path) -> None:
        assert self.flagged(tmp_path, self.FIXED) == []

    def test_field_outside_the_schema_is_flagged(self, tmp_path) -> None:
        swapped = self.FIXED.replace("refuted: { type: 'boolean' }", "holds: { type: 'boolean' }").replace("v.refuted === false", "!v.refuted")
        found = self.flagged(tmp_path, swapped)
        assert len(found) == 1 and "读 `refuted`" in found[0] and "只声明了 holds、why" in found[0]
