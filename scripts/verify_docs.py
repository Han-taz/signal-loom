#!/usr/bin/env python3
"""Mechanical verification gate for SignalLoom documentation and harness rules.

Checks:
1. All local relative Markdown links and explicit anchors resolve.
2. Every rule in docs/core-guidelines/*.md satisfies G.1 format and is indexed in README.md.
3. Every active Agent Note in .agents/notes/{proposed,implemented,rejected}/ follows the required skeleton.
4. Standing-doc wordcount budgets stay within defined ceilings.
5. Maintained Markdown and script files end with a single trailing newline.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

WORD_BUDGETS: dict[str, int] = {
    "AGENTS.md": 1200,
    "docs/AGENTS.md": 1000,
    "docs/architecture.md": 1800,
    "docs/verification.md": 1000,
}

AGENT_NOTE_CLASSES = {
    "feature",
    "bug-fix",
    "simplification",
    "architecture",
    "process",
    "testing",
}

FORBIDDEN_IMPLEMENTED_HEADINGS = {
    "## Proposal",
    "## Plan",
    "## Migration plan",
    "## Acceptance criteria",
}

LINK_RE = re.compile(r"(?<!!)\[[^\]]+\]\(([^)]+)\)")
ANCHOR_RE = re.compile(r'<a\s+id="([^"]+)"></a>')
HEADING_RE = re.compile(r"^(#{1,6})\s+(.+?)\s*$", re.MULTILINE)
RULE_HEADING_RE = re.compile(r"^##\s+([A-Z]+)\.(\d+):\s+(.+?)\s*$", re.MULTILINE)


def strip_code_blocks(text: str) -> str:
    return re.sub(r"```.*?```", "", text, flags=re.DOTALL)


def github_slug(heading: str) -> str:
    slug = heading.strip().lower()
    slug = re.sub(r"[^\w\s-]", "", slug)
    slug = re.sub(r"\s+", "-", slug)
    return slug


def collect_anchors(path: Path) -> set[str]:
    text = strip_code_blocks(path.read_text(encoding="utf-8"))
    anchors = set(ANCHOR_RE.findall(text))
    for _, heading in HEADING_RE.findall(text):
        anchors.add(github_slug(heading))
    return anchors


def iter_markdown_files() -> list[Path]:
    files: list[Path] = []
    for name in ("AGENTS.md", "README.md", "CONTRIBUTING.md"):
        p = ROOT / name
        if p.exists():
            files.append(p)
    for base in (ROOT / "docs", ROOT / ".agents" / "notes"):
        if base.exists():
            files.extend(sorted(base.rglob("*.md")))
    return files


def check_links(files: list[Path], errors: list[str]) -> None:
    anchor_cache: dict[Path, set[str]] = {}
    for md_file in files:
        text = strip_code_blocks(md_file.read_text(encoding="utf-8"))
        for raw_target in LINK_RE.findall(text):
            target = raw_target.strip().split()[0]
            if target.startswith(("http://", "https://", "mailto:")):
                continue
            if target.startswith("#"):
                target_path = md_file
                anchor = target[1:]
            else:
                if "#" in target:
                    rel_part, anchor = target.split("#", 1)
                else:
                    rel_part, anchor = target, ""
                target_path = (md_file.parent / rel_part).resolve()

            if not target_path.exists():
                errors.append(
                    f"[link] {md_file.relative_to(ROOT)}: broken link '{raw_target}'"
                )
                continue

            if anchor and target_path.is_file() and target_path.suffix == ".md":
                if target_path not in anchor_cache:
                    anchor_cache[target_path] = collect_anchors(target_path)
                if anchor not in anchor_cache[target_path]:
                    errors.append(
                        f"[anchor] {md_file.relative_to(ROOT)}: missing anchor '#{anchor}' in {target_path.relative_to(ROOT)}"
                    )


def check_core_guidelines(errors: list[str]) -> None:
    cg_dir = ROOT / "docs" / "core-guidelines"
    readme_path = cg_dir / "README.md"
    if not readme_path.exists():
        errors.append("[guidelines] missing docs/core-guidelines/README.md")
        return

    readme_text = readme_path.read_text(encoding="utf-8")
    seen_ids: set[str] = set()

    for section_file in sorted(cg_dir.glob("*.md")):
        if section_file.name == "README.md":
            continue
        raw = section_file.read_text(encoding="utf-8")
        text = strip_code_blocks(raw)
        rel = section_file.relative_to(ROOT)

        first_line = raw.splitlines()[0] if raw.splitlines() else ""
        if not re.match(r"^# [A-Z]+: .+", first_line):
            errors.append(f"[G.1] {rel}: must start with '# <Letter>: <Name>'")

        matches = list(RULE_HEADING_RE.finditer(text))
        if not matches:
            errors.append(f"[G.1] {rel}: contains no numbered rules")
            continue

        for idx, match in enumerate(matches):
            prefix, num, _title = match.groups()
            rule_id = f"{prefix}.{num}"
            anchor_id = f"{prefix.lower()}{num}"
            if rule_id in seen_ids:
                errors.append(f"[G.1] {rel}: duplicate rule ID {rule_id}")
            seen_ids.add(rule_id)

            before = text[max(0, match.start() - 60) : match.start()]
            if f'<a id="{anchor_id}"></a>' not in before:
                errors.append(
                    f"[G.1] {rel}: rule {rule_id} missing preceding anchor '<a id=\"{anchor_id}\"></a>'"
                )

            body_start = match.end()
            body_end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
            body = text[body_start:body_end]

            if "### Reason" not in body:
                errors.append(f"[G.1] {rel}: rule {rule_id} missing '### Reason'")
            if "### Enforcement" not in body:
                errors.append(f"[G.1] {rel}: rule {rule_id} missing '### Enforcement'")
            if "### Example" not in body and "### Example, bad" not in body:
                errors.append(
                    f"[G.1] {rel}: rule {rule_id} must include '### Example' or '### Example, bad'"
                )

            expected_link = f"({section_file.name}#{anchor_id})"
            if expected_link not in readme_text:
                errors.append(
                    f"[G.1] docs/core-guidelines/README.md: missing index link for {rule_id} '{expected_link}'"
                )


def check_agent_notes(errors: list[str]) -> None:
    notes_root = ROOT / ".agents" / "notes"
    if not notes_root.exists():
        return

    for lifecycle in ("proposed", "implemented", "rejected"):
        lifecycle_dir = notes_root / lifecycle
        if not lifecycle_dir.exists():
            continue
        for note in sorted(lifecycle_dir.rglob("*.md")):
            if note.name in ("README.md", "AGENTS.md"):
                continue
            rel = note.relative_to(ROOT)
            parts = note.relative_to(lifecycle_dir).parts
            if len(parts) != 2 or parts[0] not in AGENT_NOTE_CLASSES:
                errors.append(
                    f"[notes] {rel}: expected .agents/notes/{lifecycle}/<class>/yyyy-mm-dd-slug.md"
                )
                continue
            if not re.match(r"^\d{4}-\d{2}-\d{2}-[a-z0-9-]+\.md$", parts[1]):
                errors.append(
                    f"[notes] {rel}: filename must match yyyy-mm-dd-topic-slug.md"
                )

            lines = note.read_text(encoding="utf-8").splitlines()
            if len(lines) < 3 or not lines[0].startswith("# Agent Note: "):
                errors.append(f"[notes] {rel}: line 1 must start with '# Agent Note: '")
                continue

            status_line = lines[2]
            if lifecycle == "rejected":
                valid_status = status_line.startswith("Status: rejected — ")
            else:
                valid_status = status_line == f"Status: {lifecycle}"
            if not valid_status:
                errors.append(
                    f"[notes] {rel}: line 3 status '{status_line}' does not match folder '{lifecycle}'"
                )

            body = strip_code_blocks("\n".join(lines))
            headings = set(re.findall(r"^## .+$", body, flags=re.MULTILINE))
            if "## Problem" not in headings:
                errors.append(f"[notes] {rel}: missing '## Problem'")
            if "## Alternatives considered" not in headings:
                errors.append(f"[notes] {rel}: missing '## Alternatives considered'")

            if lifecycle == "implemented":
                if "## Decision" not in headings:
                    errors.append(f"[notes] {rel}: implemented note missing '## Decision'")
                if "## Consequences" not in headings:
                    errors.append(
                        f"[notes] {rel}: implemented note missing '## Consequences'"
                    )
                for bad in FORBIDDEN_IMPLEMENTED_HEADINGS:
                    if bad in headings:
                        errors.append(
                            f"[notes] {rel}: implemented note must not contain '{bad}'"
                        )
            elif lifecycle == "proposed":
                for req in ("## Proposal", "## Acceptance criteria", "## Risks"):
                    if req not in headings:
                        errors.append(f"[notes] {rel}: proposed note missing '{req}'")
            elif lifecycle == "rejected":
                if "## Proposal" not in headings:
                    errors.append(f"[notes] {rel}: rejected note missing '## Proposal'")


def check_word_budgets(errors: list[str]) -> None:
    for rel_str, ceiling in WORD_BUDGETS.items():
        path = ROOT / rel_str
        if not path.exists():
            errors.append(f"[budget] missing budgeted doc: {rel_str}")
            continue
        words = len(path.read_text(encoding="utf-8").split())
        if words > ceiling:
            errors.append(
                f"[budget] {rel_str}: {words} words exceeds ceiling of {ceiling}"
            )


def check_trailing_newlines(files: list[Path], errors: list[str]) -> None:
    targets = list(files) + sorted((ROOT / "scripts").glob("*.py"))
    for path in targets:
        data = path.read_bytes()
        if not data.endswith(b"\n") or data.endswith(b"\n\n"):
            errors.append(
                f"[newline] {path.relative_to(ROOT)}: must end with exactly one trailing newline"
            )


def main() -> int:
    errors: list[str] = []
    md_files = iter_markdown_files()
    check_links(md_files, errors)
    check_core_guidelines(errors)
    check_agent_notes(errors)
    check_word_budgets(errors)
    check_trailing_newlines(md_files, errors)

    if errors:
        print("verify_docs.py FAILED:")
        for err in errors:
            print(f"  - {err}")
        return 1

    print(f"verify_docs.py PASSED ({len(md_files)} markdown files checked)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
