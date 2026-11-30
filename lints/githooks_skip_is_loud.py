#!/usr/bin/env python3
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

NAME = "githooks_skip_is_loud"
HOOKS_DIR = Path(os.environ.get("GIT_HOOKS_DIR", Path.home() / ".githooks"))
DECLARATION = "SKIP_PYTEST_LOW_MEM"
BANNER = re.compile(r"^#+ 提交 [0-9a-f]+:钩子没有跑 pytest #+$", re.MULTILINE)
NOTE = re.compile(r"^note: 本次提交没有跑 pytest\(.+\)$", re.MULTILINE)
READING_LINES = (re.compile(r"^avail_mb=.*$", re.MULTILINE), re.compile(r"^big_python=.*$", re.MULTILINE))
ISOLATED = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1"}
PASSING = {"a.py": "x = 1\n", "tests/test_a.py": "def test_ok():\n    assert 1\n"}
UNTOUCHED = "没有跑 pytest"
TARGETED = 'import sys\nprint("targeted ran")\nsys.exit(CODE)\n'


def tail(output: str) -> str:
    return " ".join(output[-300:].split())


OUTER_GIT = ("GIT_CONFIG_PARAMETERS", "GIT_DIR", "GIT_INDEX_FILE", "GIT_WORK_TREE")


def untouched(environment: dict[str, str]) -> dict[str, str]:
    return {key: value for key, value in environment.items() if key != DECLARATION and key not in OUTER_GIT}


def git(cwd: Path, *args: str, stdin: str | None = None, check: bool = True, extra_env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["git", *args],
        cwd=cwd,
        input=stdin,
        capture_output=True,
        text=True,
        timeout=180,
        check=check,
        env={**untouched(os.environ), **ISOLATED, **(extra_env or {})},
    )


def with_readings(source: str, avail_mb: int, big_python: int) -> str | None:
    for pattern, line in zip(READING_LINES, (f"avail_mb={avail_mb}", f"big_python={big_python}")):
        source, replaced = pattern.subn(line, source)
        if replaced != 1:
            return None
    return source


def injected(scratch: Path, hooks_dir: Path, avail_mb: int, big_python: int) -> Path:
    target = scratch / "hooks" / f"{avail_mb}-{big_python}"
    if target.exists():
        return target
    target.mkdir(parents=True)
    for name in ("pre-commit", "post-commit"):
        shutil.copy(hooks_dir / name, target / name)
    readings = with_readings((hooks_dir / "pre-commit").read_text(), avail_mb, big_python)
    if readings is None:
        raise ValueError("lint 已校验过读数两行的锚点,这里不该到")
    (target / "pre-commit").write_text(readings)
    return target


def make_repo(scratch: Path, name: str, hooks_dir: Path) -> Path:
    repo = scratch / name
    repo.mkdir()
    git(repo, "init", "-q")
    git(repo, "config", "core.hooksPath", str(hooks_dir))
    git(repo, "config", "user.name", "lint")
    git(repo, "config", "user.email", "lint@example.invalid")
    return repo


def stage(repo: Path, files: dict[str, str]) -> None:
    for name, text in files.items():
        (repo / name).parent.mkdir(parents=True, exist_ok=True)
        (repo / name).write_text(text)
    git(repo, "add", "-A")


def commit(repo: Path, declared: bool = False) -> tuple[int, str]:
    result = git(repo, "commit", "-q", "-m", "c", check=False, extra_env={DECLARATION: "1"} if declared else None)
    return result.returncode, result.stdout + result.stderr


def reason_file(repo: Path) -> Path:
    path = Path(git(repo, "rev-parse", "--git-path", "hooks-skip-reason").stdout.strip())
    return path if path.is_absolute() else repo / path


def leftover(repo: Path, scenario: str) -> list[str]:
    if reason_file(repo).exists():
        return [f"{NAME}: {scenario}——原因文件没被 post-commit 删掉"]
    return []


def problem(scenario: str, detail: str) -> str:
    return f"{NAME}: {scenario}——{detail}"


def passing_tests_are_quiet(scratch: Path, hooks_dir: Path) -> list[str]:
    scenario = "测试通过的提交(读数恰在 2048 门槛上)"
    repo = make_repo(scratch, "quiet", injected(scratch, hooks_dir, 2048, 0))
    stage(repo, PASSING)
    code, output = commit(repo)
    if code != 0:
        return [problem(scenario, f"退出码 {code}: {tail(output)}")]
    if UNTOUCHED in output:
        return [problem(scenario, f"跑了测试却提示没跑: {tail(output)}")]
    return leftover(repo, scenario)


def failing_tests_block(scratch: Path, hooks_dir: Path) -> list[str]:
    scenario = "测试失败的提交(读数恰在 4096 门槛上且有 5 个大 python 进程)"
    repo = make_repo(scratch, "failing", injected(scratch, hooks_dir, 4096, 5))
    stage(repo, {"a.py": "x = 1\n", "tests/test_a.py": "def test_bad():\n    assert 0\n"})
    code, output = commit(repo)
    if code == 0:
        return [problem(scenario, "没有被拦下")]
    if UNTOUCHED in output:
        return [problem(scenario, f"提交没落盘却打了提示: {tail(output)}")]
    return leftover(repo, scenario)


def low_memory_blocks_unless_declared(scratch: Path, hooks_dir: Path) -> list[str]:
    found = []
    for avail_mb, big_python in ((1500, 0), (3000, 2)):
        reading = f"MemAvailable={avail_mb}MB、{big_python} 个大 python 进程"
        repo = make_repo(scratch, f"low-{avail_mb}-{big_python}", injected(scratch, hooks_dir, avail_mb, big_python))
        stage(repo, PASSING)
        code, output = commit(repo)
        if code == 0:
            found.append(problem("内存不足且未声明", f"读数 {reading} 没有声明也放行了: {tail(output)}"))
            found.extend(leftover(repo, "内存不足且未声明"))
            continue
        if DECLARATION not in output:
            found.append(problem("内存不足且未声明", f"读数 {reading} 拦下了,但没提示带 {DECLARATION} 重提: {tail(output)}"))
        if BANNER.search(output):
            found.append(problem("内存不足且未声明", f"读数 {reading} 被拦下时不该打横幅: {tail(output)}"))
        found.extend(leftover(repo, "内存不足且未声明"))
        code, output = commit(repo, declared=True)
        if code != 0 or not BANNER.search(output) or f"MemAvailable={avail_mb}MB" not in output:
            found.append(problem("内存不足且已声明", f"读数 {reading} 应落盘并打横幅,实际退出码 {code}: {tail(output)}"))
        found.extend(leftover(repo, "内存不足且已声明"))
    return found


def no_py_change_gets_one_line_note(scratch: Path, hooks_dir: Path) -> list[str]:
    scenario = "暂存区没有 .py"
    repo = make_repo(scratch, "nopy", injected(scratch, hooks_dir, 1500, 0))
    stage(repo, {"README.md": "hi\n"})
    code, output = commit(repo)
    if code != 0 or not NOTE.search(output):
        return [problem(scenario, f"内存不足时也应落盘并打一行 note,实际退出码 {code}: {tail(output)}")]
    if BANNER.search(output):
        return [problem(scenario, f"不适用的情况打了横幅: {tail(output)}")]
    return leftover(repo, scenario)


def repo_without_tests_commits_with_banner(scratch: Path, hooks_dir: Path) -> list[str]:
    scenario = "仓里没有测试"
    repo = make_repo(scratch, "notests", injected(scratch, hooks_dir, 8192, 0))
    stage(repo, {"a.py": "x = 1\n"})
    code, output = commit(repo)
    if code != 0:
        return [problem(scenario, f"提交被拦下(退出码 {code}): {tail(output)}")]
    if not BANNER.search(output):
        return [problem(scenario, f"落盘后没有横幅: {tail(output)}")]
    return leftover(repo, scenario)


def linked_worktree_gets_banner_and_leaves_nothing(scratch: Path, hooks_dir: Path) -> list[str]:
    scenario = "链接工作树里的提交"
    main = make_repo(scratch, "linked", injected(scratch, hooks_dir, 1500, 0))
    stage(main, {"README.md": "base\n"})
    commit(main)
    worktree = scratch / "linked-wt"
    git(main, "worktree", "add", "-q", "-b", "side", str(worktree))
    stage(worktree, {"a.py": "x = 1\n"})
    code, output = commit(worktree, declared=True)
    if code != 0 or not BANNER.search(output):
        return [problem(scenario, f"声明跳过内存后应落盘并打横幅,实际退出码 {code}: {tail(output)}")]
    return leftover(worktree, scenario)


def stale_reason_file_is_not_misattributed(scratch: Path, hooks_dir: Path) -> list[str]:
    scenario = "上一次中断留下的原因文件"
    repo = make_repo(scratch, "stale", injected(scratch, hooks_dir, 8192, 0))
    stage(repo, {"a.py": "x = 1\n", "work/pytest_targeted.py": TARGETED.replace("CODE", "0")})
    stale = "陈旧原因"
    reason_file(repo).write_text(f"warn\n{stale}\n")
    code, output = commit(repo)
    if code != 0:
        return [problem(scenario, f"退出码 {code}: {tail(output)}")]
    if stale in output:
        return [problem(scenario, f"被算到了这次没有跳过的提交头上: {tail(output)}")]
    return leftover(repo, scenario)


def huge_stage(repo: Path, first: str) -> None:
    blob = git(repo, "hash-object", "-w", "--stdin", stdin="x\n").stdout.strip()
    paths = [first, *(f"pkg/sub_{'n' * 190}_{number:05d}.py" for number in range(10000))]
    git(repo, "update-index", "--index-info", stdin="".join(f"100644 {blob}\t{path}\n" for path in paths))


def secrets_check_survives_huge_staged_list(scratch: Path, hooks_dir: Path) -> list[str]:
    scenario = "约 2MB 的暂存清单里藏着 .env"
    repo = make_repo(scratch, "huge-env", injected(scratch, hooks_dir, 8192, 0))
    huge_stage(repo, "dir/.env")
    code, output = commit(repo)
    if code == 0 or "secrets staged" not in output:
        return [problem(scenario, f"没被拦下,退出码 {code}: {tail(output)}")]
    return leftover(repo, scenario)


def huge_py_list_is_not_mistaken_for_no_py(scratch: Path, hooks_dir: Path) -> list[str]:
    scenario = "约 2MB 的纯 .py 暂存清单"
    repo = make_repo(scratch, "huge-py", injected(scratch, hooks_dir, 1500, 0))
    huge_stage(repo, "zz.py")
    code, output = commit(repo)
    if code == 0 or "内存不足" not in output:
        return [problem(scenario, f"被当成「无 .py 变更」放行了,没走到内存门槛,实际退出码 {code}: {tail(output)}")]
    code, output = commit(repo, declared=True)
    if code != 0 or not BANNER.search(output) or "内存不足" not in output or "无 .py" in output:
        return [problem(scenario, f"声明后应打内存原因的横幅,实际退出码 {code}: {tail(output)}")]
    return leftover(repo, scenario)


def targeted_script_exit_code_is_passed_through(scratch: Path, hooks_dir: Path) -> list[str]:
    scenario = "选点脚本路径"
    found = []
    for script_code in (0, 3):
        repo = make_repo(scratch, f"targeted-{script_code}", injected(scratch, hooks_dir, 8192, 0))
        stage(repo, {"a.py": "x = 1\n", "work/pytest_targeted.py": TARGETED.replace("CODE", str(script_code))})
        code, output = commit(repo)
        if "targeted ran" not in output:
            found.append(problem(scenario, f"脚本没有被调用: {tail(output)}"))
        if script_code == 0 and (code != 0 or "no tests ran" in output):
            found.append(problem(scenario, f"脚本通过时应直接放行而不跑全量,实际退出码 {code}: {tail(output)}"))
        if script_code != 0 and code == 0:
            found.append(problem(scenario, "脚本失败时提交没有被拦下"))
    return found


SCENARIOS = {
    "passing_tests_are_quiet": passing_tests_are_quiet,
    "failing_tests_block": failing_tests_block,
    "low_memory_blocks_unless_declared": low_memory_blocks_unless_declared,
    "no_py_change_gets_one_line_note": no_py_change_gets_one_line_note,
    "repo_without_tests_commits_with_banner": repo_without_tests_commits_with_banner,
    "linked_worktree_gets_banner_and_leaves_nothing": linked_worktree_gets_banner_and_leaves_nothing,
    "stale_reason_file_is_not_misattributed": stale_reason_file_is_not_misattributed,
    "secrets_check_survives_huge_staged_list": secrets_check_survives_huge_staged_list,
    "huge_py_list_is_not_mistaken_for_no_py": huge_py_list_is_not_mistaken_for_no_py,
    "targeted_script_exit_code_is_passed_through": targeted_script_exit_code_is_passed_through,
}


def missing_tools() -> str | None:
    if shutil.which("git") is None or shutil.which("python3") is None:
        return "无 git 或 python3"
    try:
        probe = subprocess.run(["python3", "-c", "import pytest, xdist"], capture_output=True, text=True, timeout=60, env=untouched(os.environ))
    except OSError:
        return "python3 起不来"
    return None if probe.returncode == 0 else "python3 导入不了 pytest/xdist"


def lint(hooks_dir: Path | None = None, only: list[str] | None = None) -> list[str]:
    hooks_dir = hooks_dir or HOOKS_DIR
    if not (hooks_dir / "pre-commit").is_file() or missing_tools():
        return []
    found = []
    if not (hooks_dir / "post-commit").is_file():
        found.append(f"{NAME}: post-commit 不存在——跳过测试的提交落盘后没有任何提示")
    if with_readings((hooks_dir / "pre-commit").read_text(), 8192, 0) is None:
        found.append(f"{NAME}: pre-commit 里读内存的两行(avail_mb=…／big_python=…)认不出来了,lint 注入不了读数")
    if found:
        return found
    with tempfile.TemporaryDirectory(prefix="githooks-lint-") as tmp:
        scratch = Path(tmp)
        for name, scenario in SCENARIOS.items():
            if only and name not in only:
                continue
            try:
                found.extend(scenario(scratch, hooks_dir))
            except (OSError, subprocess.SubprocessError) as error:
                found.append(f"{NAME}: {name} 执行失败: {error!r}")
    return found


if __name__ == "__main__":
    found = lint()
    for item in found:
        print(item)
    skip = None if (HOOKS_DIR / "pre-commit").is_file() else f"没有 {HOOKS_DIR}"
    skip = skip or missing_tools()
    if skip:
        print(f"{NAME}: skip({skip})")
        sys.exit(0)
    print(f"{NAME}: ok(跳过必留痕;内存不足未声明即拦,声明才跳过并打横幅;没有测试不再拦;大清单下 secrets 检查不漏)" if not found else "")
    sys.exit(1 if found else 0)
