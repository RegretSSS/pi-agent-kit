#!/usr/bin/env python3
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def replay() -> list[str]:
    driver = ROOT / "tests" / "memory_core_driver.mjs"
    if not driver.exists():
        return ["tests/memory_core_driver.mjs 不存在——无法重放同库双连接开关"]
    with tempfile.TemporaryDirectory(prefix="kit-mempool-") as root:
        result = subprocess.run(["node", "--experimental-strip-types", str(driver), root, "connection-pool", "{}"], capture_output=True, text=True, cwd=ROOT, timeout=60)
    if result.returncode != 0:
        return [f"驱动失败: {result.stderr.strip()[-300:]}"]
    out = json.loads(result.stdout)
    expected = {"afterFirstOpen": 1, "afterSecondOpen": 1, "afterSecondClose": 1, "afterAllClosed": 0}
    return [f"{key}={out.get(key)} 应为 {want}——同库只许一条连接,关一个持有者不能留下主文件句柄" for key, want in expected.items() if out.get(key) != want]


def single_entry() -> list[str]:
    violations = []
    for path in sorted((ROOT / "extensions").glob("*.ts")):
        hits = len(re.findall(r"new DatabaseSync\(", path.read_text(errors="ignore")))
        if path.name == "memory.ts":
            if hits != 1:
                violations.append(f"memory.ts 里 new DatabaseSync( 出现 {hits} 次,应为 1 次(池的唯一入口)——绕过池自开连接,子会话清理后主文件句柄必残留")
        elif hits:
            violations.append(f"{path.name} 自开 sqlite 连接——同进程另一连接持锁时关闭只归还 wal/shm,主文件 fd 挂到 inode 的 pending 列表")
    source = (ROOT / "extensions" / "memory.ts").read_text(errors="ignore")
    for needle, why in (
        ('Symbol.for("pi-agent-kit.memory.connections")', "池必须挂在 globalThis 的 Symbol.for 键上——主会话与子会话各是一份模块实例,模块级 Map 共享不到"),
        ("refs += 1", "open() 未计引用"),
        ("refs -= 1", "close() 未释放引用"),
        ("held.delete(key)", "引用归零未摘除池项——下次 acquire 会拿到已关闭的连接"),
        ("shared.db.close()", "引用归零未关连接"),
    ):
        if needle not in source:
            violations.append(f"memory.ts 缺 {needle}——{why}")
    if not re.search(r'pi\.on\("session_start".{0,200}?scoped\?\.close\(\)', source, re.DOTALL):
        violations.append("session_start 覆盖 scoped 前未先 close——惰性建过的旧 store 持着引用永不归还")
    return violations


def main() -> int:
    violations = replay() + single_entry()
    if violations:
        print(f"memory_connection_pooled: {len(violations)} 处违规")
        for violation in violations:
            print(f"  - {violation}")
        return 1
    print("memory_connection_pooled: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
