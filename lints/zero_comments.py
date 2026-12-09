#!/usr/bin/env python3
import bisect
import os
import re
import sys
import tokenize
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", "__pycache__", ".pytest_cache", "node_modules", ".venv"}
SCRIPT_SUFFIXES = {".sh"}
TYPESCRIPT_SUFFIXES = {".ts", ".mts"}
NOTICE_OPENING = re.compile(r"^(?:#|//)\s*Copyright\b")
COMMENT_OPENING = re.compile(r"^(?:#|//)")
WORD = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]*|\d[\w.]*")
AFTER_THESE_AN_OPERAND = frozenset(["(", "[", "{", ",", "=", ":", ";", "!", "&", "|", "?", "+", "-", "*", "/", "%", "^", "~", "<", ">", "@"])
AFTER_THESE_A_VALUE = frozenset(["++", "--", "?.", ")", "]"])
WORDS_BEFORE_AN_OPERAND = frozenset(["return", "typeof", "case", "in", "of", "delete", "void", "instanceof", "new", "do", "else", "yield", "await", "throw"])
STATEMENT_HEADS = frozenset(["if", "while", "for"])


def opening_notice_lines(lines: list[str]) -> int:
    first = 1 if lines[:1] and lines[0].startswith("#!") else 0
    if first >= len(lines) or not NOTICE_OPENING.match(lines[first].strip()):
        return first
    end = first + 1
    while end < len(lines) and COMMENT_OPENING.match(lines[end].strip()):
        end += 1
    return end


def python_comments(path: Path, exempt: int) -> list[tuple[int, str]]:
    found = []
    with path.open("rb") as handle:
        for token in tokenize.tokenize(handle.readline):
            if token.type == tokenize.COMMENT and token.start[0] > exempt:
                found.append((token.start[0], token.string))
    return found


def script_comments(lines: list[str], exempt: int) -> list[tuple[int, str]]:
    return [(number, line.strip()) for number, line in enumerate(lines, start=1) if number > exempt and line.strip().startswith("#")]


def quoted_end(text: str, at: int) -> int:
    quote = text[at]
    at += 1
    while at < len(text):
        if text[at] == "\\":
            at += 2
        elif text[at] == quote:
            return at + 1
        elif text[at] == "\n":
            return at
        else:
            at += 1
    return at


def regular_expression_end(text: str, at: int) -> int:
    at += 1
    in_class = False
    while at < len(text):
        if text[at] == "\\":
            at += 2
            continue
        if text[at] == "\n":
            return at
        if text[at] == "[":
            in_class = True
        elif text[at] == "]":
            in_class = False
        elif text[at] == "/" and not in_class:
            at += 1
            while at < len(text) and (text[at].isalnum() or text[at] in "_$"):
                at += 1
            return at
        at += 1
    return at


def typescript_comments(text: str, lines: list[str]) -> list[tuple[int, str]]:
    starts = [0]
    starts.extend(match.end() for match in re.finditer("\n", text))
    row_of = lambda at: bisect.bisect_right(starts, at) - 1
    exempt = opening_notice_lines(lines)
    found: list[tuple[int, str]] = []
    before: str | None = None
    statement_head_parens: list[bool] = []
    open_braces_per_interpolation: list[int] = []
    inside_template = False
    at = 0
    while at < len(text):
        char = text[at]
        following = text[at + 1 : at + 2]
        if inside_template:
            if text.startswith("${", at):
                open_braces_per_interpolation.append(0)
                inside_template = False
                before = None
                at += 2
            else:
                if char == "`":
                    inside_template = False
                    before = "value"
                at += 2 if char == "\\" else 1
        elif char.isspace():
            at += 1
        elif char == "/" and following == "/":
            stop = text.find("\n", at)
            end = len(text) if stop < 0 else stop
            row = row_of(at)
            if row + 1 > exempt:
                found.append((row + 1, text[at:end].strip()))
            at = end
        elif char == "/" and following == "*":
            stop = text.find("*/", at + 2)
            end = len(text) if stop < 0 else stop + 2
            found.extend((row + 1, lines[row].strip()) for row in range(row_of(at), row_of(end - 1) + 1) if row + 1 > exempt)
            at = end
        elif char in "'\"":
            at = quoted_end(text, at)
            before = "value"
        elif char == "`":
            inside_template = True
            at += 1
        elif char == "(":
            statement_head_parens.append(before in STATEMENT_HEADS)
            before = char
            at += 1
        elif char == ")":
            statement_head = statement_head_parens.pop() if statement_head_parens else False
            before = "operand" if statement_head else "value"
            at += 1
        elif char == "{":
            if open_braces_per_interpolation:
                open_braces_per_interpolation[-1] += 1
            before = char
            at += 1
        elif char == "}":
            if open_braces_per_interpolation and open_braces_per_interpolation[-1] == 0:
                open_braces_per_interpolation.pop()
                inside_template = True
            else:
                if open_braces_per_interpolation:
                    open_braces_per_interpolation[-1] -= 1
                before = char
            at += 1
        elif char == "/":
            operand_follows = before is None or before == "operand" or before in AFTER_THESE_AN_OPERAND or before in WORDS_BEFORE_AN_OPERAND
            at = regular_expression_end(text, at) if operand_follows else at + 1
            before = "value" if operand_follows else "/"
        else:
            word = WORD.match(text, at)
            if word:
                before = word.group(0)
                at = word.end()
            elif text[at : at + 2] in AFTER_THESE_A_VALUE:
                before = "value"
                at += 2
            else:
                before = char
                at += 1
    return found


def lint(root: Path | None = None) -> list[str]:
    root = root or ROOT
    violations = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or any(part in SKIP_DIRS for part in path.parts):
            continue
        if path.suffix == ".py":
            with path.open("rb") as handle:
                lines = handle.read().decode("utf-8", "replace").splitlines()
            found = python_comments(path, opening_notice_lines(lines))
        elif path.suffix in SCRIPT_SUFFIXES:
            lines = path.read_text(errors="ignore").splitlines()
            found = script_comments(lines, opening_notice_lines(lines))
        elif path.suffix in TYPESCRIPT_SUFFIXES:
            lines = path.read_text(errors="ignore").splitlines()
            found = typescript_comments("\n".join(lines), lines)
        else:
            continue
        violations.extend(f"{path}:{number}: {text}" for number, text in found)
    return violations


if __name__ == "__main__":
    found = lint(Path(os.environ.get("LINT_ROOT", ROOT)))
    for line in found:
        print(line)
    if found:
        print(f"zero_comments: {len(found)} 处注释违规(想写注释 = 命名不够好,去改名)")
        sys.exit(1)
    print("zero_comments: ok")
    sys.exit(0)
