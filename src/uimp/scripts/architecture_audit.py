"""Architecture audit helper for tracking refactor progress.

The goal is intentionally modest: give maintainers a quick, dependency-free
snapshot of module size and a few coupling/safety signals. It is not a linter;
it is a baseline meter for the architecture plan.
"""

from __future__ import annotations

import argparse
import ast
import json
from dataclasses import asdict, dataclass
from pathlib import Path


DEFAULT_SCAN_ROOTS = ("src/uimp", "uimp_core")
DEFAULT_PATTERNS = (
    "st." + "session_state",
    "unsafe_allow_html" + "=True",
    "except " + "Exception",
    "time." + "sleep",
    "json." + "dump",
    "json." + "load",
    "pd." + "read_csv",
    "to_csv",
    "iloc[",
)


@dataclass(frozen=True)
class FileAudit:
    path: str
    lines: int
    functions: int
    classes: int
    largest_function: str | None
    largest_function_lines: int
    largest_class: str | None
    largest_class_lines: int
    pattern_counts: dict[str, int]


def _node_span(node: ast.AST) -> int:
    start = getattr(node, "lineno", 0) or 0
    end = getattr(node, "end_lineno", start) or start
    return max(0, end - start + 1)


def audit_file(path: Path, root: Path) -> FileAudit:
    text = path.read_text(encoding="utf-8", errors="ignore")
    line_count = len(text.splitlines())
    functions: list[tuple[str, int]] = []
    classes: list[tuple[str, int]] = []

    try:
        tree = ast.parse(text)
    except SyntaxError:
        tree = ast.Module(body=[], type_ignores=[])

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.append((node.name, _node_span(node)))
        elif isinstance(node, ast.ClassDef):
            classes.append((node.name, _node_span(node)))

    largest_function = max(functions, key=lambda item: item[1], default=(None, 0))
    largest_class = max(classes, key=lambda item: item[1], default=(None, 0))
    rel_path = path.relative_to(root).as_posix()

    return FileAudit(
        path=rel_path,
        lines=line_count,
        functions=len(functions),
        classes=len(classes),
        largest_function=largest_function[0],
        largest_function_lines=largest_function[1],
        largest_class=largest_class[0],
        largest_class_lines=largest_class[1],
        pattern_counts={pattern: text.count(pattern) for pattern in DEFAULT_PATTERNS},
    )


def collect_audit(root: Path, scan_roots: tuple[str, ...] = DEFAULT_SCAN_ROOTS) -> dict:
    files: list[FileAudit] = []
    for scan_root in scan_roots:
        base = root / scan_root
        if not base.exists():
            continue
        for path in sorted(base.rglob("*.py")):
            if "__pycache__" in path.parts:
                continue
            files.append(audit_file(path, root))

    totals = {
        "files": len(files),
        "lines": sum(item.lines for item in files),
        "functions": sum(item.functions for item in files),
        "classes": sum(item.classes for item in files),
        "patterns": {
            pattern: sum(item.pattern_counts.get(pattern, 0) for item in files)
            for pattern in DEFAULT_PATTERNS
        },
    }
    largest_files = sorted(files, key=lambda item: item.lines, reverse=True)[:10]
    largest_functions = sorted(
        (item for item in files if item.largest_function),
        key=lambda item: item.largest_function_lines,
        reverse=True,
    )[:10]
    largest_classes = sorted(
        (item for item in files if item.largest_class),
        key=lambda item: item.largest_class_lines,
        reverse=True,
    )[:10]

    return {
        "root": str(root),
        "scan_roots": list(scan_roots),
        "totals": totals,
        "largest_files": [asdict(item) for item in largest_files],
        "largest_functions": [asdict(item) for item in largest_functions],
        "largest_classes": [asdict(item) for item in largest_classes],
    }


def _print_text(report: dict) -> None:
    totals = report["totals"]
    print("UIMP architecture audit")
    print(f"Root: {report['root']}")
    print(
        f"Files: {totals['files']} | Lines: {totals['lines']} | "
        f"Functions: {totals['functions']} | Classes: {totals['classes']}"
    )
    print("\nLargest files:")
    for item in report["largest_files"]:
        print(f"  {item['lines']:5d}  {item['path']}")
    print("\nLargest functions:")
    for item in report["largest_functions"]:
        print(
            f"  {item['largest_function_lines']:5d}  "
            f"{item['path']}::{item['largest_function']}"
        )
    print("\nLargest classes:")
    for item in report["largest_classes"]:
        print(
            f"  {item['largest_class_lines']:5d}  "
            f"{item['path']}::{item['largest_class']}"
        )
    print("\nPattern counts:")
    for pattern, count in totals["patterns"].items():
        print(f"  {count:5d}  {pattern}")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Report architecture baseline metrics.")
    parser.add_argument("--root", default=".", help="Project root to scan.")
    parser.add_argument(
        "--format",
        choices=("text", "json"),
        default="text",
        help="Output format.",
    )
    args = parser.parse_args(argv)

    report = collect_audit(Path(args.root).resolve())
    if args.format == "json":
        print(json.dumps(report, indent=2))
    else:
        _print_text(report)


if __name__ == "__main__":
    main()
