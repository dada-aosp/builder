#!/usr/bin/env python3
"""Static repository linter for AOSP/CLO build compatibility and path hygiene."""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Iterable, Sequence

DISALLOWED_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("external-tree:vendor/lineage", re.compile(r"vendor/lineage")),
    ("external-tree:vendor/custom", re.compile(r"vendor/custom")),
    ("external-tree:hardware/qcom-caf", re.compile(r"hardware/qcom-caf")),
    ("external-tree:hardware/lineage", re.compile(r"hardware/lineage")),
    ("external-namespace:vendor.lineage.", re.compile(r"vendor\.lineage\.")),
    ("external-namespace:org.lineageos.", re.compile(r"org\.lineageos\.")),
    ("non-aosp-macro:add-radio-file-sha1-checked", re.compile(r"add-radio-file-sha1-checked")),
    ("non-aosp-var:PRODUCT_BUILD_PROP_OVERRIDES", re.compile(r"\bPRODUCT_BUILD_PROP_OVERRIDES\b")),
    ("external-tree:pixelos", re.compile(r"pixelos", re.IGNORECASE)),
    ("host-home-path", re.compile(r"/home/[a-zA-Z0-9._-]+/")),
)

COPYRIGHT_LINE_RE = re.compile(r"(?:SPDX-FileCopyrightText|\bCopyright\b)", re.IGNORECASE)

SKIP_DIR_NAMES = frozenset({
    ".git",
    ".agent",
    "__pycache__",
    "out",
    "out-kernel",
    "tests",
    "docs",
})

SKIP_FILE_NAMES = frozenset({
    "lint_repo.py",
    "README.md",
    "local.env",
})

TEXT_SUFFIXES = frozenset({
    ".mk", ".bp", ".xml", ".rc", ".te", ".sh", ".py", ".c", ".cc", ".cpp", ".h", ".hpp",
    ".java", ".kt", ".aidl", ".prop", ".env", ".txt", ".conf", ".json", ".policy", ".fstab", ".patch",
})


def should_scan_file(file_path: Path) -> bool:
    if file_path.name in SKIP_FILE_NAMES:
        return False
    if file_path.suffix.lower() in TEXT_SUFFIXES:
        return True
    if file_path.name in (
        "Android.bp", "Android.mk", "BoardConfig.mk", "Makefile",
        "file_contexts", "property_contexts", "service_contexts", "genfs_contexts", "hwservice_contexts",
    ):
        return True
    return False


def scan_paths(roots: Sequence[Path]) -> list[str]:
    findings: list[str] = []
    for root in roots:
        if not root.exists():
            continue
        for path in sorted(root.rglob("*")):
            if any(part in SKIP_DIR_NAMES for part in path.parts):
                continue
            if not path.is_file() or not should_scan_file(path):
                continue
            try:
                content = path.read_text(encoding="utf-8", errors="ignore")
            except OSError:
                continue
            for line_no, line in enumerate(content.splitlines(), start=1):
                if COPYRIGHT_LINE_RE.search(line):
                    continue
                for label, pattern in DISALLOWED_PATTERNS:
                    if pattern.search(line):
                        findings.append(f"{path}:{line_no}: disallowed '{label}' -> {line.strip()}")
    return findings


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Lint repositories for AOSP/CLO compatibility and path hygiene.")
    parser.add_argument("paths", nargs="+", help="Directories to scan")
    args = parser.parse_args(list(argv) if argv is not None else None)

    findings = scan_paths([Path(p) for p in args.paths])
    if findings:
        print(f"[ERROR] Repo lint found {len(findings)} disallowed reference(s):", file=sys.stderr)
        for item in findings[:50]:
            print(f"  {item}", file=sys.stderr)
        return 1
    print(f"[INFO] Repo lint PASS (0 issues across {len(args.paths)} path(s))")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
