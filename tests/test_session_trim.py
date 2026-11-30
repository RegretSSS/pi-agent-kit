import importlib.util
import shutil
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parent.parent
TRIMMED = "会话历史已裁剪:共 209 条,窗口外 205 条只留骨架(留最近 3 次压缩;文件没动)"
LOST = "会话历史里有条目(「u1」)的正文从会话文件里读不回来,它只剩骨架"
WIRING = {
    "steps": [["session_start", 0], ["compact-retry"], ["compact", 0], ["tree", 0], ["shutdown"], ["start-after-shutdown"]],
    "firstNotes": [TRIMMED],
    "coldAfterStart": True,
    "stormText": "第 197 条",
    "longOnes": [70000, 150000],
    "pendingAfterStorm": [2000],
    "settledCold": True,
    "notesAfterStorm": 1,
    "clearedAfterShutdown": True,
    "lostValue": [[], ""],
    "lostWarns": [LOST],
}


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


def pure(source: str | None = None) -> dict:
    ready()
    return load("session_trim_keeps_context").drive("pure", {"source": source} if source else {})["pure"]


def test_anchor_opens_at_the_first_entry_the_chosen_compaction_kept():
    out = pure()
    assert out["anchors"] == [15, 10, 5, 5]
    assert out["orphan"] == [None, 12, 7]
    assert out["none"] is None


def test_policy_defaults_and_the_adaptive_gate():
    out = pure()
    plain = {"enabled": True, "keepCompactions": 3, "minEntries": 3000}
    assert out["policies"] == [plain, plain, {**plain, "enabled": False}, plain, plain, {**plain, "keepCompactions": 7}, {**plain, "minEntries": 40}]
    assert out["plans"] == [None, 5, 15, None, 10, None, 5]


def test_cold_entries_keep_their_shape_and_lose_only_the_heavy_fields():
    frost = pure()["frost"]
    assert frost["order"] == ["head", "u1", "c1", "a1", "x1", "n1"]
    assert frost["report"] == {"total": 5, "kept": 2, "cold": 3, "fresh": 3, "refrozen": 0}
    assert frost["untouched"] == {"total": 5, "kept": 2, "cold": 3, "fresh": 0, "refrozen": 0}
    assert frost["reread"] == {"total": 5, "kept": 2, "cold": 3, "fresh": 0, "refrozen": 0}
    assert frost["shapes"] == {
        "u1": {"cold": [True], "value": {"id": "u1", "parentId": None, "type": "message", "message": {"role": "user", "content": []}}},
        "c1": {"cold": [True, True], "value": {"id": "c1", "parentId": "u1", "type": "compaction", "firstKeptEntryId": "a1", "tokensBefore": 10, "summary": ""}},
        "a1": {"cold": [True], "value": {"id": "a1", "parentId": "c1", "type": "message", "message": {"role": "assistant", "usage": {"input": 5}, "content": []}}},
        "x1": {"cold": [False], "value": {"id": "x1", "parentId": "a1", "type": "custom", "customType": "note", "data": {"hello": "world"}}},
        "n1": {"cold": [], "value": {"id": "n1", "parentId": "x1", "type": "session_info", "name": "名字"}},
    }


def test_factory_trims_on_start_compact_and_tree_and_rearms_after_a_storm():
    wiring = pure()["wiring"]
    assert {key: wiring[key] for key in WIRING} == WIRING


def test_trim_keeps_everything_the_model_and_the_tools_see():
    ready()
    mod = load("session_trim_keeps_context")
    assert mod.check(mod.replay()) == []


def test_each_regression_flagged(tmp_path) -> None:
    ready()
    mod = load("session_trim_keeps_context")
    source = (REPO / "extensions" / "session-trim.ts").read_text()

    def mutated(text: str, *edits: tuple[str, str]) -> str:
        for before, after in edits:
            assert text.count(before) == 1, f"锚点不唯一: {before!r}"
            text = text.replace(before, after)
        return text

    def written(name: str, text: str) -> str:
        target = tmp_path / f"{name}.ts"
        target.write_text(text)
        return str(target)

    cases = [
        ("window-blind", mutated(source, ('if (entry.type === "session" || window.has(entry.id)) continue;', 'if (entry.type === "session") continue;')), {}, ["窗口里的条目应原样留在内存里", "应把窗口外的条目冷掉"]),
        ("window-at-compaction", mutated(source, ('const at = firstKept === undefined ? -1 : path.findIndex((entry) => entry.id === firstKept);', "const at = -1;"), ("return chosen === compactions[compactions.length - 1] ? undefined : chosen;", "return chosen;")), {"sessionTrim": {"keepCompactions": 1, "minEntries": 10}}, ["窗口里的条目应原样留在内存里", "应把窗口外的条目冷掉"]),
        ("entry-dropping", mutated(source, ("const state = chill(store, manager, index);", "manager.fileEntries.splice(index, 1);\n\t\tmanager.byId.delete(entry.id);\n\t\tconst state = 0;")), {}, ["裁剪前后条目总数变了", "底栏累计与花费拆分变了", "裁剪前后todo 状态变了"]),
        ("read-back-broken", mutated(source, ("const real = readBack(store, entry);", "const real = undefined as TrimEntry | undefined;")), {}, ["冷条目被访问时应从会话文件读回原样正文", "整份读一遍"]),
        ("no-refreeze", mutated(source, ("const seen = (entry as Holder)[STORE] !== undefined;", "if ((entry as Holder)[STORE]) return COLD.none;\n\tconst seen = (entry as Holder)[STORE] !== undefined;")), {}, ["读回过的条目重裁时应再次变冷"]),
        ("flush-blind", mutated(source, (" || manager.flushed !== true", "")), {}, ["不落盘的会话不该裁"]),
        ("gate-dropped", mutated(source, (" || anchor <= policy.minEntries", "")), {}, ["可裁的前缀没超过阈值的小会话不该裁"]),
        ("lost-silent", mutated(source, ("\tstore.hooks?.warn(`会话历史里有条目(「${entry.id}」)的正文从会话文件里读不回来,它只剩骨架`);\n", "")), {}, ["正文从文件里读不回来时应退成空值"]),
    ]
    for name, text, settings, expected in cases:
        assert text != source, f"变异没有生效: {name}"
        problems = mod.check(mod.replay(written(name, text), settings or None))
        found = sorted({needle for item in problems for needle in expected if needle in item})
        assert sorted(set(found)) == sorted(set(expected)), f"{name}: 应报 {expected},实际 {problems}"

    wiring_cases = [
        ("compact-deaf", mutated(source, ('\tpi.on("session_compact", (event, ctx) => {\n\t\tif (!event.willRetry) later(ctx);\n\t});\n', "")), ["steps"]),
        ("retry-blind", mutated(source, ("if (!event.willRetry) later(ctx);", "later(ctx);")), ["steps"]),
        ("tree-deaf", mutated(source, ('\tpi.on("session_tree", (_event, ctx) => later(ctx));\n', "")), ["steps"]),
        ("rearm-deaf", mutated(source, ("\tif (store.thawed >= RESTLESS) store.hooks?.rearm();\n", "")), ["pendingAfterStorm", "settledCold"]),
        ("shutdown-deaf", mutated(source, ("\t\tlive = false;\n\t\tclearTimeout(timer);\n", "\t\tclearTimeout(timer);\n")), ["steps"]),
    ]
    for name, text, expected in wiring_cases:
        assert text != source, f"变异没有生效: {name}"
        wiring = pure(written(name, text))["wiring"]
        differing = sorted(key for key in WIRING if wiring[key] != WIRING[key])
        assert differing and set(expected) <= set(differing), f"{name}: 应报 {expected},实际不同的字段 {differing}"
