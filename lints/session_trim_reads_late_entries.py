#!/usr/bin/env python3
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
NAME = "session_trim_reads_late_entries"
SCENARIO = "late"
SOURCE = ROOT / "extensions" / "session-trim.ts"
FIXED = "const real = offset === undefined ? undefined : readLine(store.file, offset);"
BROKEN = "if (offset === undefined) return undefined;\n\t\tconst real = readLine(store.file, offset);"
LOST = "偏移表建好之后才追加的条目被裁剪后读不回原样正文"


def helper(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "lints" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def replay(source: Path) -> dict:
    with tempfile.TemporaryDirectory(prefix="kit-trim-late-") as work:
        return helper("session_trim_keeps_context").drive(SCENARIO, {"dir": work, "source": str(source)})[SCENARIO]


def deviations(out: dict) -> list[str]:
    found = []
    if not out["first"] or not out["earlyCold"] or not out["earlyBack"]:
        found.append(f"夹具应先裁一次、再成功回读一条旧的冷条目(偏移表在这一步建起来): 裁 {out['first']}、变冷 {out['earlyCold']}、读回原样 {out['earlyBack']}")
    if not out["second"]:
        found.append(f"夹具应再裁一次: {out['second']}")
    if not out["cold"]:
        found.append("偏移表建好之后追加的条目落到窗口外后应变冷")
    if not out["whole"]:
        found.append(f"{LOST}(偏移表里没有它就放弃了)")
    if not out["stillWhole"]:
        found.append("读回后来追加的条目之后,先前读回过的旧条目应仍读得回原样正文")
    if out["warns"]:
        found.append(f"正文都读得回时不该告警: {out['warns']} 条")
    return found


def reverted(source: str) -> list[str]:
    with tempfile.TemporaryDirectory(prefix="kit-trim-late-old-") as hold:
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
        found.append(f"把「缺 id 就放弃」还原回来再重放,「{LOST}」没有重现,或夹具走样——这条 lint 抓不住它要抓的问题: {red}")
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
    print(f"{NAME}: ok(偏移表建好之后才追加的条目落到窗口外被裁剪后,照样读回原样正文,先前读回过的旧条目也仍读得回,不告警)" if not found else "")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main())
