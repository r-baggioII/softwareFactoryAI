"""Splits source files into chunks: functions and classes where tree-sitter knows the
language, blocks of lines elsewhere and for the code between functions."""

from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import PurePosixPath

import tree_sitter_javascript
import tree_sitter_python
from tree_sitter import Language, Node, Parser

MAX_LINES = 80  # a function longer than this is split into its inner functions and blocks
WINDOW = 50  # lines per block of code outside functions, or in files without a grammar
MIN_LINES = 3  # blocks with fewer non-blank lines are dropped
SMALL = 8  # neighbouring chunks shorter than this are merged, up to GROUP lines
GROUP = 30


@dataclass(frozen=True)
class Chunk:
    path: str
    start_line: int  # 1-based, inclusive
    end_line: int
    kind: str  # function, method, class, block
    symbol: str | None
    text: str

    def embedding_input(self) -> str:
        """What gets embedded: the path and symbol carry meaning the code alone may not."""
        head = f"{self.path}" + (f" · {self.symbol}" if self.symbol else "")
        return f"{head}\n{self.text}"


@cache
def _languages() -> dict[str, Language]:
    js = Language(tree_sitter_javascript.language())
    py = Language(tree_sitter_python.language())
    return {".js": js, ".mjs": js, ".cjs": js, ".jsx": js, ".py": py}


FUNCTION_NODES = {
    "function_declaration": "function",
    "generator_function_declaration": "function",
    "method_definition": "method",
    "class_declaration": "class",
    "function_definition": "function",  # Python
    "class_definition": "class",  # Python
}
ANONYMOUS_FUNCTIONS = {"arrow_function", "function_expression", "function"}


def _text(node: Node | None) -> str:
    return node.text.decode(errors="replace") if node is not None and node.text else ""


def _name(node: Node) -> str | None:
    """The name a function-like node is known by, including `const f = () => …`."""
    name = node.child_by_field_name("name")
    if name is not None:
        return _text(name)
    parent = node.parent
    if parent is None:
        return None
    if parent.type == "variable_declarator":
        return _text(parent.child_by_field_name("name")) or None
    if parent.type == "assignment_expression":
        return _text(parent.child_by_field_name("left")) or None
    if parent.type == "pair":
        return _text(parent.child_by_field_name("key")) or None
    return None


def _kind(node: Node) -> str | None:
    if node.type in FUNCTION_NODES:
        return FUNCTION_NODES[node.type]
    if node.type in ANONYMOUS_FUNCTIONS and _name(node):
        return "function"
    return None


def _qualified(node: Node, name: str) -> str:
    """`Board.save` for a method, so the symbol table can tell methods apart."""
    parent = node.parent
    while parent is not None:
        if parent.type in ("class_declaration", "class_definition"):
            owner = _text(parent.child_by_field_name("name"))
            return f"{owner}.{name}" if owner else name
        parent = parent.parent
    return name


def _windows(
    path: str, lines: list[str], spans: list[tuple[int, int]], owner: Callable[[int], str | None]
) -> list[Chunk]:
    """Blocks of at most WINDOW lines over the given 0-based, inclusive line spans."""
    out: list[Chunk] = []
    for first, last in spans:
        start = first
        while start <= last:
            end = min(start + WINDOW - 1, last)
            body = lines[start : end + 1]
            if sum(1 for line in body if line.strip()) >= MIN_LINES:
                out.append(Chunk(path, start + 1, end + 1, "block", owner(start), "\n".join(body)))
            start = end + 1
    return out


def chunk_file(path: str, source: str) -> list[Chunk]:
    lines = source.splitlines()
    if not lines:
        return []
    language = _languages().get(PurePosixPath(path).suffix)
    if language is None:
        return _windows(path, lines, [(0, len(lines) - 1)], lambda _: None)

    tree = Parser(language).parse(source.encode())
    chunks: list[Chunk] = []
    covered = [False] * len(lines)
    containers: list[tuple[int, int, str]] = []  # functions too long to be one chunk

    def visit(node: Node) -> None:
        kind = _kind(node)
        first, last = node.start_point.row, node.end_point.row
        if kind is not None:
            name = _name(node)
            symbol = _qualified(node, name) if name else None
            if last - first + 1 <= MAX_LINES:
                chunks.append(
                    Chunk(
                        path, first + 1, last + 1, kind, symbol, "\n".join(lines[first : last + 1])
                    )
                )
                for row in range(first, last + 1):
                    covered[row] = True
                return
            if symbol:
                containers.append((first, last, symbol))
        for child in node.children:
            visit(child)

    visit(tree.root_node)

    def owner(row: int) -> str | None:
        inside = [c for c in containers if c[0] <= row <= c[1]]
        return min(inside, key=lambda c: c[1] - c[0])[2] if inside else None

    spans: list[tuple[int, int]] = []
    row = 0
    while row < len(lines):
        if covered[row]:
            row += 1
            continue
        start = row
        while row < len(lines) and not covered[row]:
            row += 1
        spans.append((start, row - 1))
    chunks += _windows(path, lines, spans, owner)
    return _merge_small(sorted(chunks, key=lambda c: (c.start_line, c.end_line)), lines)


def _size(c: Chunk) -> int:
    return c.end_line - c.start_line + 1


def _merge_small(chunks: list[Chunk], lines: list[str]) -> list[Chunk]:
    """One-line helpers embed poorly alone; neighbours together say more."""
    out: list[Chunk] = []
    for c in chunks:
        prev = out[-1] if out else None
        if (
            prev is not None
            and _size(prev) < GROUP
            and _size(c) < SMALL
            and (prev.kind == "group" or _size(prev) < SMALL)
            and c.start_line - prev.end_line <= 2
            and c.end_line - prev.start_line + 1 <= GROUP
        ):
            names = [n for n in (prev.symbol, c.symbol) if n]
            out[-1] = Chunk(
                prev.path,
                prev.start_line,
                c.end_line,
                "group",
                ", ".join(names) or None,
                "\n".join(lines[prev.start_line - 1 : c.end_line]),
            )
        else:
            out.append(c)
    return out
