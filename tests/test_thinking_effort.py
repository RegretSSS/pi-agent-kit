import importlib.util
import json
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
DRIVER = REPO / "tests" / "thinking_effort_driver.mjs"
SOURCE = REPO / "extensions" / "thinking-effort.ts"


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, REPO / "lints" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def pure(source: Path | None = None) -> dict:
    if shutil.which("node") is None:
        pytest.skip("无 node")
    result = subprocess.run(
        ["node", "--experimental-strip-types", "--no-warnings", str(DRIVER), *([str(source)] if source else [])],
        capture_output=True,
        text=True,
        cwd=REPO,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr[-800:]
    return json.loads(result.stdout)


LIFTED = {"model": "zcode/GLM-5.4", "thinking": {"type": "adaptive", "display": "summarized"}, "output_config": {"effort": "max"}, "max_tokens": 128000}
EXPECTED = {
    "budgetedAs": ["high", "high", None, None, None, None],
    "budgetOf": [16384, 32768, 2048],
    "declared": ["max", None, None, None, None, None, None],
    "asEffort": [LIFTED, None, None, None, None],
    "event": "before_provider_request",
    "wired": {
        "max": LIFTED,
        "untouched": "enabled",
        "otherModel": None,
        "customBudget": LIFTED,
        "customBudgetMismatch": None,
        "defaultBudgetAgain": LIFTED,
        "high": None,
        "off": None,
        "noCurrentModel": None,
        "alreadyAdaptive": None,
        "noDisplay": LIFTED,
        "chat": None,
        "empty": None,
    },
}


def differing(got, wanted=EXPECTED, path: str = "") -> list[str]:
    if isinstance(wanted, dict) and isinstance(got, dict):
        return [item for key in wanted for item in differing(got.get(key), wanted[key], f"{path}.{key}" if path else key)]
    if isinstance(wanted, list) and isinstance(got, list):
        return [item for index, (one, other) in enumerate(zip(got, wanted)) for item in differing(one, other, f"{path}.{index}")]
    return [] if got == wanted else [f"{path}: 应为 {json.dumps(wanted, ensure_ascii=False)},实得 {json.dumps(got, ensure_ascii=False)}"]


def test_pure_mapping_and_wiring():
    assert differing(pure()) == []


def test_each_regression_flagged(tmp_path):
    if shutil.which("node") is None:
        pytest.skip("无 node")
    source = SOURCE.read_text()

    def mutated(before: str, after: str) -> str:
        assert source.count(before) == 1, f"锚点不唯一: {before!r}"
        return source.replace(before, after)

    pure_cases = [
        ("model-blind", mutated('\t\tif ((body as Body).model !== ctx.model?.id) return undefined;\n', ""), ["wired.otherModel"]),
        ("budget-blind", mutated("body.thinking.budget_tokens !== expectedBudget || ", ""), ["wired.customBudgetMismatch"]),
        ("type-inverted", mutated('if (body.thinking?.type !== "enabled" || body.thinking.budget_tokens !== expectedBudget || body.output_config !== undefined) return undefined;', 'if (body.thinking?.type === "enabled") return undefined;'), ["asEffort.0", "asEffort.3"]),
    ]
    for name, text, keys in pure_cases:
        assert text != source, f"变异没有生效: {name}"
        target = tmp_path / f"{name}.ts"
        target.write_text(text)
        found = differing(pure(target))
        assert sorted(key for key in keys if any(key in item for item in found)) == sorted(keys), f"{name}: 应报 {keys},实际 {found}"

    mod = load("thinking_effort_wire")
    pi = mod.pi_binary()
    if pi is None or mod.pi_package_root(pi) is None:
        pytest.skip("无已安装的 pi")
    wire_cases = [
        ("level-gate", mutated('return typeof level === "string" && level in BUDGETED_AS ? BUDGETED_AS[level as Level] : undefined;', 'return typeof level === "string" ? "high" : undefined;'), ["high-kept", "low-kept", "off-kept"], ["high 档没有信息丢失"]),
        ("budget-shape", mutated('return { ...body, thinking: { type: "adaptive", display }, output_config: { effort } };', 'return { ...body, thinking: { type: "enabled", display, budget_tokens: expectedBudget }, output_config: { effort } };'), ["max-lifted"], ["max 档应改发 adaptive"]),
    ]
    for name, text, only, needles in wire_cases:
        assert text != source, f"变异没有生效: {name}"
        target = tmp_path / f"{name}.ts"
        target.write_text(text)
        found = mod.lint(pi, target, only)
        assert all(any(needle in problem for problem in found) for needle in needles), f"{name}: 应报 {needles},实际 {found}"
