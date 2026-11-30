#!/usr/bin/env bash
set -euo pipefail

CC_CONFIG="${HOME}/.claude.json"
PI_MCP="${HOME}/.pi/agent/mcp.json"
SYNC_SERVERS=("zai-mcp-server" "web-search-prime" "web-reader")

if [[ ! -f "${CC_CONFIG}" ]]; then
	echo "sync-mcp: ${CC_CONFIG} 不存在" >&2
	exit 1
fi

python3 - "${CC_CONFIG}" "${PI_MCP}" "${SYNC_SERVERS[@]}" <<'PY'
import json
import os
import pathlib
import sys

cc_path, pi_path = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
wanted = sys.argv[3:]
sources = json.loads(cc_path.read_text()).get("mcpServers", {})
missing = [name for name in wanted if name not in sources]
if missing:
    print(f"sync-mcp: CC 配置缺 server: {', '.join(missing)}", file=sys.stderr)
    sys.exit(1)

cache = pathlib.Path(os.environ.get("NPM_CONFIG_CACHE", pathlib.Path.home() / ".npm")) / "_npx"


def wrapped_package(server):
    args = server.get("args") or []
    command = server.get("command")
    if command == "npx":
        spec = next((arg for arg in args if not arg.startswith("-")), None)
    elif command == "npm" and args[:1] == ["exec"]:
        spec = next((arg for arg in args[1:] if not arg.startswith("-")), None)
    else:
        spec = None
    if spec is None or spec == "--":
        return None
    if not spec.startswith("@"):
        return spec.split("@", 1)[0]
    scope, _, rest = spec.partition("/")
    return f"{scope}/{rest.split('@', 1)[0]}"


def installed_entry(package):
    found = sorted(cache.glob(f"*/node_modules/{package}/package.json"), key=lambda path: path.stat().st_mtime)
    if not found:
        return None
    manifest = found[-1]
    declared = json.loads(manifest.read_text()).get("bin")
    if isinstance(declared, dict):
        wanted_bin = package.rsplit("/", 1)[-1]
        declared = declared.get(wanted_bin) if wanted_bin in declared else next(iter(declared.values()), None) if len(declared) == 1 else None
    if not isinstance(declared, str):
        return None
    entry = manifest.parent / declared
    return entry if entry.is_file() else None


def unwrapped(server):
    package = wrapped_package(server)
    entry = installed_entry(package) if package else None
    if entry is None:
        return server, None
    return {**server, "command": "node", "args": [str(entry.resolve())]}, package


pi = {"mcpServers": {}}
if pi_path.exists():
    pi = json.loads(pi_path.read_text())
servers = pi.setdefault("mcpServers", {})
rewritten = {}
for name in wanted:
    servers[name], package = unwrapped(sources[name])
    if package:
        rewritten[name] = package
pi_path.parent.mkdir(parents=True, exist_ok=True)
pi_path.write_text(json.dumps(pi, ensure_ascii=False, indent=1) + "\n")
pi_path.chmod(0o600)

for name in wanted:
    print(f"sync-mcp: synced {name}")
for name, package in rewritten.items():
    print(f"sync-mcp: rewrote {name}: npx/npm exec {package} → node {servers[name]['args'][0]}(少了包装进程;npx 缓存被清后重跑本脚本即可)")
kept = sorted(name for name in servers if name not in wanted)
print(f"sync-mcp: kept {', '.join(kept) if kept else '(none)'}")
PY
