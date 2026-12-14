#!/usr/bin/env python3
"""Deterministic git branch name, commit message, and PR title gate.

Enforces the conventions defined in docs/development.md:
- Branch names: `main`, `develop`, or `<type>/[<issue>-]<short-kebab-slug>`
  where `<type>` is in {feat, fix, docs, refactor, test, perf, ci, chore}, max 60 chars.
- Commit headers / PR titles: Conventional Commits 1.0.0
  `<type>[(<scope>)][!]: <subject>` (<= 72 chars, lowercase start, no trailing period),
  with merge-commit exemptions.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

LONG_LIVED_BRANCHES = {"main", "develop"}

BRANCH_TYPES = ("feat", "fix", "docs", "refactor", "test", "perf", "ci", "chore")
COMMIT_TYPES = (*BRANCH_TYPES, "release", "revert")

BRANCH_MAX_LEN = 60
HEADER_MAX_LEN = 72

BRANCH_RE = re.compile(
    rf"^({'|'.join(BRANCH_TYPES)})/([0-9]+-)?[a-z0-9]+(-[a-z0-9]+)*$"
)
COMMIT_HEADER_RE = re.compile(
    rf"^({'|'.join(COMMIT_TYPES)})(\([a-z0-9]+(-[a-z0-9]+)*\))?(!)?: ([a-z0-9].*)$"
)
MERGE_EXEMPT_RE = re.compile(
    r"^Merge (pull request #\d+|branch '|remote-tracking branch '|[0-9a-f]{40} into [0-9a-f]{40}$)"
)
GITHUB_SQUASH_PR_SUFFIX_RE = re.compile(r"\s+\(#\d+\)$")


def validate_branch_name(branch: str) -> list[str]:
    name = branch.strip()
    if not name:
        return ["[branch] empty branch name"]
    if name in LONG_LIVED_BRANCHES:
        return []
    errors: list[str] = []
    if len(name) > BRANCH_MAX_LEN:
        errors.append(
            f"[branch] '{name}' is {len(name)} chars (max {BRANCH_MAX_LEN})"
        )
    if not BRANCH_RE.match(name):
        errors.append(
            f"[branch] '{name}' must match '<type>/[<issue>-]<short-kebab-slug>' "
            f"with type in {{{', '.join(BRANCH_TYPES)}}}"
        )
    return errors


def validate_commit_header(header: str, *, label: str = "commit") -> list[str]:
    line = header.strip()
    if not line:
        return [f"[{label}] empty subject line"]
    if MERGE_EXEMPT_RE.match(line):
        return []

    errors: list[str] = []
    # Strip GitHub's auto-appended squash PR number suffix (` (#123)`) for length/punctuation checks.
    effective_line = GITHUB_SQUASH_PR_SUFFIX_RE.sub("", line)
    if len(effective_line) > HEADER_MAX_LEN:
        errors.append(
            f"[{label}] '{line}' is {len(effective_line)} chars (max {HEADER_MAX_LEN})"
        )
    if effective_line.endswith("."):
        errors.append(f"[{label}] '{line}' must not end with a trailing period")
    if not COMMIT_HEADER_RE.match(effective_line):
        errors.append(
            f"[{label}] '{line}' must match '<type>[(<scope>)][!]: <lowercase-subject>' "
            f"with type in {{{', '.join(COMMIT_TYPES)}}}"
        )
    return errors


def extract_first_subject(raw_message: str) -> str:
    for line in raw_message.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        return stripped
    return ""


def git_output(args: list[str]) -> str:
    proc = subprocess.run(
        ["git", *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Verify branch name, commit messages, and PR titles."
    )
    parser.add_argument("--branch", help="Validate an explicit branch name")
    parser.add_argument(
        "--current-branch",
        action="store_true",
        help="Validate the current git branch name",
    )
    parser.add_argument(
        "--commit-msg-file",
        type=Path,
        help="Validate the subject line in a git commit-msg file",
    )
    parser.add_argument("--pr-title", help="Validate a pull request title")
    parser.add_argument(
        "--commit-range",
        help="Validate all commit subjects in a git rev range (e.g. origin/develop..HEAD)",
    )
    args = parser.parse_args()

    no_explicit_mode = not any(
        [
            args.branch,
            args.current_branch,
            args.commit_msg_file,
            args.pr_title,
            args.commit_range,
        ]
    )

    errors: list[str] = []
    checked: list[str] = []

    if args.branch:
        errors.extend(validate_branch_name(args.branch))
        checked.append(f"branch={args.branch}")

    if args.current_branch or no_explicit_mode:
        current = git_output(["branch", "--show-current"])
        if current:
            errors.extend(validate_branch_name(current))
            checked.append(f"current-branch={current}")

    if args.commit_msg_file:
        subject = extract_first_subject(
            args.commit_msg_file.read_text(encoding="utf-8")
        )
        errors.extend(validate_commit_header(subject, label="commit-msg"))
        checked.append(f"commit-msg={args.commit_msg_file}")

    if args.pr_title is not None:
        errors.extend(validate_commit_header(args.pr_title, label="pr-title"))
        checked.append("pr-title")

    if args.commit_range:
        raw_log = git_output(["log", "--no-merges", "--format=%s", args.commit_range])
        subjects = [line for line in raw_log.splitlines() if line.strip()]
        for subj in subjects:
            errors.extend(validate_commit_header(subj, label="commit"))
        checked.append(f"commits={len(subjects)}")
    elif no_explicit_mode:
        head_subj = git_output(["log", "-1", "--format=%s"])
        errors.extend(validate_commit_header(head_subj, label="HEAD"))
        checked.append("HEAD")

    if errors:
        print("verify_git_conventions.py FAILED:")
        for err in errors:
            print(f"  - {err}")
        return 1

    print(f"verify_git_conventions.py PASSED ({', '.join(checked)})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
