#!/usr/bin/env python3
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BLOCK = re.compile(r"```js\n(.*?)```", re.DOTALL)
QUOTED = re.compile(r"'(?:[^'\\\n]|\\.)*'|\"(?:[^\"\\\n]|\\.)*\"|`(?:[^`\\]|\\.)*`")
COLLECTION_ASSIGNED = re.compile(r"\b(?:const|let|var)\s+([A-Za-z_$][\w$]*)\s*=\s*(?:await\s+)?[A-Za-z_$][\w$.]*\s*\(")
SCHEMAS_IN_CALL = re.compile(r"\bschema\s*:\s*([A-Za-z_$][\w$]*)\s*[,}]")
CALLBACK_PARAMETER = re.compile(r"(?:\(\s*([A-Za-z_$][\w$]*)\s*\)|(?<![\w$.])([A-Za-z_$][\w$]*))\s*=>")
CHAIN_STEP = re.compile(r"\s*\.\s*([A-Za-z_$][\w$]*)\s*\(")
TRANSFORMING = {"map", "flatMap"}


def blanked(text: str) -> str:
    return QUOTED.sub(lambda match: re.sub(r"[^\n]", " ", match.group(0)), text)


def closed(text: str, opening: int) -> int:
    depth = 0
    for index in range(opening, len(text)):
        if text[index] in "([{":
            depth += 1
        elif text[index] in ")]}":
            depth -= 1
            if depth == 0:
                return index + 1
    return len(text)


def keys_at_top(body: str) -> set[str]:
    keys: set[str] = set()
    depth = 0
    for match in re.finditer(r"[{}\[\]]|(?<![\w$.])([A-Za-z_$][\w$]*)\s*:", body):
        if match.group(1) is None:
            depth += 1 if match.group(0) in "{[" else -1
        elif depth == 0:
            keys.add(match.group(1))
    return keys


def properties(block: str, schema: str) -> set[str] | None:
    match = re.search(rf"\b{re.escape(schema)}\s*=\s*\{{", block)
    if match is None:
        return None
    body = block[match.end() : closed(block, match.end() - 1) - 1]
    listing = re.search(r"\bproperties\s*:\s*\{", body)
    if listing is None:
        return set()
    return keys_at_top(body[listing.end() : closed(body, listing.end() - 1) - 1])


def fields_read(argument: str) -> list[str]:
    fields = []
    for callback in CALLBACK_PARAMETER.finditer(argument):
        name = callback.group(1) or callback.group(2)
        fields.extend(match.group(1) for match in re.finditer(rf"(?<![\w$.]){re.escape(name)}\.([A-Za-z_$][\w$]*)", argument))
    return fields


def lint(root: Path | None = None) -> list[str]:
    root = root or ROOT
    problems = []
    for path in sorted((root / "skills").glob("*/SKILL.md")):
        text = path.read_text(encoding="utf-8")
        for block in BLOCK.finditer(text):
            bare = blanked(block.group(1))
            rule = f"skill_votes_read_schema_fields: {path.relative_to(root)}"
            line = lambda offset: text.count("\n", 0, block.start(1) + offset) + 1
            for schema in dict.fromkeys(SCHEMAS_IN_CALL.findall(bare)):
                if properties(bare, schema) is None:
                    problems.append(f"{rule}:{line(0)} 代码块用了 schema {schema} 却没在同块声明——计票读的字段无从核对")
            for assigned in COLLECTION_ASSIGNED.finditer(bare):
                collection = assigned.group(1)
                call_end = closed(bare, assigned.end() - 1)
                used = list(dict.fromkeys(SCHEMAS_IN_CALL.findall(bare[assigned.start() : call_end])))
                if not used:
                    continue
                declared: set[str] = set()
                for schema in used:
                    declared |= properties(bare, schema) or set()
                for use in re.finditer(rf"(?<![\w$.]){re.escape(collection)}\b", bare[call_end:]):
                    origin = call_end + use.start()
                    position = call_end + use.end()
                    while (step := CHAIN_STEP.match(bare, position)) is not None:
                        argument_end = closed(bare, step.end() - 1)
                        for field in fields_read(bare[step.end() : argument_end - 1]):
                            if field not in declared:
                                problems.append(f"{rule}:{line(origin)} 从 {collection} 的结果里读 `{field}`,而带它的 agent 调用用的 schema {'、'.join(used)} 只声明了 {'、'.join(sorted(declared))}——字段名对不上时 `!v.<字段>` 恒为支持,照抄的脚本把反驳全算成存活")
                        if step.group(1) in TRANSFORMING:
                            break
                        position = argument_end
    return problems


if __name__ == "__main__":
    found = lint()
    for item in found:
        print(item)
    print("skill_votes_read_schema_fields: ok" if not found else "")
    sys.exit(1 if found else 0)
