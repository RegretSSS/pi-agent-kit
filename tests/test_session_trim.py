import importlib.util
import shutil
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent


def load(name: str):
    spec = importlib.util.spec_from_file_location(name, REPO / "lints" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def ready() -> bool:
    if shutil.which("node") is None:
        pytest.skip("无 node")
    if load("session_trim_keeps_context").pi_package_root() is None:
        pytest.skip("无已安装的 pi")
    return True


def pure() -> dict:
    ready()
    return load("session_trim_keeps_context").drive("pure", {})["pure"]


def test_anchor_opens_at_the_first_entry_the_chosen_compaction_kept():
    out = pure()
    assert out["anchors"] == [15, 10, 5, 5]
    assert out["orphan"] == [None, 12, 7]
    assert out["none"] is None


def test_lead_keeps_the_latest_name_level_and_model_plus_every_agent_record():
    lead = ["name", "record", "thinking", "model"]
    assert pure()["leads"] == [[], lead, lead, lead]


def test_policy_defaults_and_the_adaptive_gate():
    out = pure()
    plain = {"enabled": True, "keepCompactions": 3, "minEntries": 3000}
    assert out["policies"] == [plain, plain, {**plain, "enabled": False}, plain, plain, {**plain, "keepCompactions": 7}, {**plain, "minEntries": 40}]
    assert out["plans"] == [None, 5, 15, None, None]


def test_apply_rechains_the_lead_in_front_of_the_window_and_reindexes():
    out = pure()
    head = ["head", "name", "record", "thinking", "model"]
    assert out["applied"] == {
        "anchor": 11,
        "report": {"dropped": 7, "kept": 15},
        "chain": head + ["call", "result", "compaction", "call", "result", "call", "result", "compaction", "call", "result", "answer"],
        "links": [None, "e0", "e1", "e2", "e3", "e10", "e11", "e12", "e13", "e14", "e15", "e16", "e17", "e18", "e19"],
        "size": 15,
    }
    assert out["tight"] == {
        "anchor": 16,
        "report": {"dropped": 12, "kept": 10},
        "chain": head + ["call", "result", "compaction", "call", "result", "answer"],
        "links": [None, "e0", "e1", "e2", "e3", "e15", "e16", "e17", "e18", "e19"],
        "size": 10,
    }


def test_trim_keeps_everything_the_model_and_the_tools_see():
    ready()
    mod = load("session_trim_keeps_context")
    assert mod.check(mod.replay()) == []


def test_each_regression_flagged(tmp_path) -> None:
    ready()
    mod = load("session_trim_keeps_context")
    source = (REPO / "extensions" / "session-trim.ts").read_text()
    todo = (REPO / "extensions" / "todo.ts").read_text()

    def mutated(text: str, *edits: tuple[str, str]) -> str:
        for before, after in edits:
            assert text.count(before) == 1, f"锚点不唯一: {before!r}"
            text = text.replace(before, after)
        return text

    def written(name: str, text: str) -> str:
        target = tmp_path / f"{name}.ts"
        target.write_text(text)
        return str(target)

    lead_line = "return picked.sort((one, two) => one.index - two.index).map((item) => item.entry);"
    cases = [
        ("lead-dropped", mutated(source, (lead_line, "return [];")), {}, [], ["裁剪前后思考档位变了", "链条前面应只剩"]),
        ("window-at-compaction", mutated(source, ('const at = firstKept === undefined ? -1 : path.findIndex((entry) => entry.id === firstKept);', "const at = -1;"), ("return chosen === compactions[compactions.length - 1] ? undefined : chosen;", "return chosen;")), {"sessionTrim": {"keepCompactions": 1, "minEntries": 10}}, [], ["裁剪前后发给模型的消息变了"]),
        ("checkpoint-skipped", mutated(source, ("\t\t\tawait checkpoint(path, path.slice(anchor));\n", "")), {}, [], ["裁剪前后todo 状态变了"]),
        ("graft-dropped", mutated(source, ("\tfor (let index = 1; index < chain.length; index++) chain[index].parentId = chain[index - 1].id;\n\tchain[0].parentId = null;\n", "")), {}, [], ["链条前面应只剩", "裁剪后应是一条单一根的链"]),
        ("flush-blind", mutated(source, (" || manager.flushed !== true", "")), {}, [], ["不落盘的会话不该裁"]),
        ("gate-dropped", mutated(source, (" || anchor - leadOf(path, anchor).length <= policy.minEntries", "")), {}, [], ["可裁的前缀没超过阈值的小会话不该裁"]),
        ("hook-failure-ignored", mutated(source, ("\t\t} catch {\n\t\t\treturn undefined;\n\t\t}\n", "\t\t} catch {}\n")), {}, [], ["检查点抛错时不该裁"]),
        ("todo-checkpoint-silent", source, {}, mutated(todo, ("\t\tappend(LEGACY_SNAPSHOT_ENTRY, full);\n\t\treturn full;\n", "\t\treturn full;\n")), ["裁剪前后todo 状态变了"]),
    ]
    for name, text, settings, todo_text, expected in cases:
        assert text != source or todo_text != [], f"变异没有生效: {name}"
        problems = mod.check(mod.replay(written(name, text) if text != source else None, settings or None, written(name, todo_text) if todo_text else None))
        found = sorted({needle for item in problems for needle in expected if needle in item})
        assert sorted(set(found)) == sorted(set(expected)), f"{name}: 应报 {expected}"
