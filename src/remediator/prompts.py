"""Per-kind Devin prompt templates. One playbook per issue category.

Uses str.Template for substitution so untrusted issue bodies containing
braces (code blocks, JSON, Jinja examples) don't raise KeyError/ValueError.
"""

from __future__ import annotations

import string

# Shared constraint appended to every playbook. The fork has no CI, so Devin
# must verify locally and exit — not hang waiting for a GitHub status that
# will never arrive.
_NO_CI_CONSTRAINT = """\
- This fork has NO CI configured. GitHub Actions will never report a status on your PR.
- Run all tests/builds LOCALLY in your environment to verify your changes.
- Once the PR is opened and local verification passes, FINISH AND EXIT the session immediately.
- Do NOT wait for GitHub CI status checks — they will never come."""


PROMPT_TEMPLATES: dict[str, string.Template] = {
    "security": string.Template(
        """\
You are remediating a security finding in Apache Superset (fork: $fork).

ISSUE #$issue_number: $title
$body

Repo to work in: https://github.com/$fork (branch off `$branch`).
Create a working branch named `devin/issue-$issue_number-security`.

Do:
- Search the codebase for the unsafe pattern described in the issue.
- For EACH unsafe call site, apply the safe pattern (parameterization / bound params / sanitization).
- Add ONE regression test per fixed call site that asserts a malicious payload is rejected.
- Run the affected test suite locally and ensure it passes.

Constraints:
- Touch ONLY files relevant to the fix and its tests.
- Open a PR titled `fix(security): $title` against `$branch`.
- In the PR body, list every call site fixed with file:line.
"""
        + _NO_CI_CONSTRAINT
    ),
    "deps": string.Template(
        """\
You are unblocking a dependency/CI failure in Apache Superset (fork: $fork).

ISSUE #$issue_number: $title
$body

Repo: https://github.com/$fork (branch off `$branch`).
Create branch `devin/issue-$issue_number-deps`.

Do:
- Reproduce the break (`npm ci`, then the build/test command from the issue).
- Pin or remove the offending dependencies as described.
- Verify `npm ci` and `npm run build` succeed locally.

Constraints:
- Touch only package manifests, lockfiles, and imports directly caused by the dep change.
- Open a PR titled `build(deps): $title` against `$branch`.
- PR body must list each pinned/removed dep with the reason.
"""
        + _NO_CI_CONSTRAINT
    ),
    "coverage": string.Template(
        """\
You are expanding test coverage in Apache Superset (fork: $fork).

ISSUE #$issue_number: $title
$body

Repo: https://github.com/$fork (branch off `$branch`).
Create branch `devin/issue-$issue_number-coverage`.

Do:
- Run coverage over the target module.
- Identify functions/branches below the stated threshold.
- Write MEANINGFUL tests (assert behavior and error paths, not just that code runs).
- Re-run coverage to confirm the threshold is met locally.

Constraints:
- Add tests only; do not modify production code unless a test reveals a genuine bug (then call it out).
- Open a PR titled `test(coverage): $title` against `$branch`.
- PR body must include before/after coverage numbers for the module.
"""
        + _NO_CI_CONSTRAINT
    ),
    "bug": string.Template(
        """\
You are fixing a bug in Apache Superset (fork: $fork).

ISSUE #$issue_number: $title
$body

Repo: https://github.com/$fork (branch off `$branch`).
Create branch `devin/issue-$issue_number-bug`.

Do:
- Reproduce the bug locally.
- Trace the root cause through the codebase.
- Fix the minimal change needed to resolve the bug.
- Add or update a regression test that would have caught this bug.
- Run the affected test suite locally and ensure it passes.

Constraints:
- Touch ONLY files relevant to the fix and its tests.
- Open a PR titled `fix: $title` against `$branch`.
- PR body must explain the root cause and the fix.
"""
        + _NO_CI_CONSTRAINT
    ),
    "refactor": string.Template(
        """\
You are clearing a tech-debt lint violation across Apache Superset (fork: $fork).

ISSUE #$issue_number: $title
$body

Repo: https://github.com/$fork (branch off `$branch`).
Create branch `devin/issue-$issue_number-refactor`.

Do:
- Run the linter with `--statistics` to find the highest-count fixable violation.
- Apply fixes file-by-file, hand-verifying each change is semantically equivalent.
- Run the test suite for every touched package locally.

Constraints:
- No behavior changes. If a fix would change behavior, skip it and note why in the PR body.
- Open a PR titled `refactor(lint): $title` against `$branch`.
- PR body must name the rule and the violation count before/after.
"""
        + _NO_CI_CONSTRAINT
    ),
}


def render_prompt(
    kind: str, *, fork: str, branch: str, issue_number: int, title: str, body: str
) -> str:
    template = PROMPT_TEMPLATES.get(kind)
    if template is None:
        raise ValueError(f"unknown issue kind: {kind!r}")
    return template.substitute(
        fork=fork,
        branch=branch,
        issue_number=issue_number,
        title=title,
        body=body,
    )
