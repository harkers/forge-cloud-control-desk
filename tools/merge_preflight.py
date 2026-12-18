#!/usr/bin/env python3
# Managed by harkers/repo-standards at revision dc663a21. Use .repo-standards.yml overrides instead of editing this header away.
"""Check a branch before starting work on it, and again before merging it.

Worktree isolation is per-task. It stops two agents sharing a *checkout*; it does
nothing about two agents editing the same *files*. Three collisions happened in
one session:

1. A branch implementing a feature was merged while another agent's open PR
   implemented the same feature. The port took a snapshot of in-flight work and
   the other PR conflicted.
2. That merge turned `main` red because the adopted test assumed a scanner the
   other agent's environment lacked; a follow-up PR fixed it minutes later.
3. A branch was re-prepared for work that had already landed under a different
   PR number, because its tree had no way to know.

The first failure was avoidable at merge time: open PRs were checked twenty
minutes before the merge, and not again. So this tool answers three questions,
and any "yes" is a stop:

* **Already landed?** — the branch has no patches absent from the base, so
  merging it changes nothing and re-doing its work is waste.
* **Local overlap?** — another unmerged local branch touches the same files.
* **Remote overlap?** — an open PR on Forgejo touches the same files. Needs
  `FORGEJO_TOKEN` (API base `FORGEJO_URL`, default https://forge.harker.systems);
  reported as unchecked when unavailable rather than assumed clean. The GitHub
  mirror is never consulted: its PRs are not the estate's.

An overlap someone has already reviewed is acknowledged in the branch's own PR
description with a line such as `Overlap-reviewed: #106` (several numbers may
follow, e.g. `#106, #107`). That PR's overlap is then reported as advisory, not
blocking. Before this, a long-lived open PR blocked every PR touching the same
file, and the only way through was to close it for the length of a merge.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path


def _git(root: Path, *args: str) -> tuple[int, str]:
    proc = subprocess.run(
        ["git", *args], cwd=root, capture_output=True, text=True, check=False
    )
    return proc.returncode, proc.stdout


def resolve_ref(root: Path, branch: str) -> str:
    """`branch`, or `origin/<branch>` when only the remote-tracking ref exists (CI PR checkouts)."""
    for ref in (branch, f"origin/{branch}"):
        if _git(root, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")[0] == 0:
            return ref
    return branch


def changed_files(root: Path, base: str, branch: str) -> set[str]:
    """Files the branch changes relative to the merge base with `base`."""
    code, out = _git(root, "diff", "--name-only", f"{base}...{branch}")
    if code != 0:
        return set()
    return {line.strip() for line in out.splitlines() if line.strip()}


def already_landed(root: Path, base: str, branch: str) -> bool:
    """True when no patch on the branch is absent from the base."""
    code, out = _git(root, "cherry", base, branch)
    if code != 0:
        return False
    return not any(line.startswith("+") for line in out.splitlines())


def local_branches(root: Path) -> list[str]:
    code, out = _git(root, "for-each-ref", "--format=%(refname:short)", "refs/heads")
    return [b.strip() for b in out.splitlines() if b.strip()] if code == 0 else []


def local_overlaps(
    root: Path, base: str, branch: str, files: set[str]
) -> list[tuple[str, list[str]]]:
    """Other unmerged local branches touching any of `files`."""
    overlaps: list[tuple[str, list[str]]] = []
    for other in local_branches(root):
        if other in (branch, base):
            continue
        if already_landed(root, base, other):
            continue
        shared = sorted(files & changed_files(root, base, other))
        if shared:
            overlaps.append((other, shared))
    return overlaps


def _forgejo_repo(root: Path) -> str | None:
    """`owner/repo` from the CI environment, else from the `origin` URL."""
    if os.environ.get("GITHUB_REPOSITORY"):
        return os.environ["GITHUB_REPOSITORY"]
    code, url = _git(root, "remote", "get-url", "origin")
    m = re.search(r"[/:]([^/:]+/[^/]+?)(?:\.git)?/?$", url.strip()) if code == 0 else None
    return m.group(1) if m else None


def _forgejo_pages(api: str, path: str, token: str) -> list[dict]:
    """Every item of a paginated Forgejo list endpoint."""
    items: list[dict] = []
    sep = "&" if "?" in path else "?"
    for page in range(1, 101):  # 5,000 items: far beyond any open-PR backlog
        req = urllib.request.Request(
            f"{api}{path}{sep}limit=50&page={page}",
            headers={"Authorization": f"token {token}", "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            batch = json.loads(resp.read() or b"[]")
        if not batch:
            break
        items.extend(batch)
    return items


_REVIEWED_LINE = re.compile(r"^[ \t]*Overlap-reviewed:[ \t]*(.+)$", re.IGNORECASE | re.MULTILINE)


def reviewed_overlaps(body: str | None) -> set[int]:
    """PR numbers acknowledged by `Overlap-reviewed: #N[, #M ...]` lines in `body`."""
    numbers: set[int] = set()
    for line in _REVIEWED_LINE.findall(body or ""):
        numbers.update(int(n) for n in re.findall(r"#(\d+)", line))
    return numbers


_OWN_PR_REF = re.compile(r"refs/pull/(\d+)/")


def own_pr_number() -> int | None:
    """The pull request this run belongs to, from CI's `GITHUB_REF` (`refs/pull/98/merge`).

    The head *name* is not always available — a push event carries no
    `GITHUB_HEAD_REF` — and CI then passes `--branch HEAD`, which matches no pull
    request, so the run listed its own PR as an overlap of itself (repo-standards #98).
    """
    match = _OWN_PR_REF.search(os.environ.get("GITHUB_REF", ""))
    return int(match.group(1)) if match else None


def remote_overlaps(
    root: Path, branch: str, files: set[str]
) -> tuple[list[tuple[int, str, list[str]]], str, set[int]]:
    """Open Forgejo PRs touching any of `files`. Returns (overlaps, note, reviewed),
    where `reviewed` holds the PR numbers this branch's own open PR acknowledges.
    The run's own PR is identified by head name, by `GITHUB_REF` and by the
    checked-out commit."""
    token = os.environ.get("FORGEJO_TOKEN")
    repo = _forgejo_repo(root)
    if not token or not repo:
        return [], "FORGEJO_TOKEN or repository unknown — open PRs NOT checked", set()
    api = os.environ.get("FORGEJO_URL", "https://forge.harker.systems").rstrip("/") + "/api/v1"

    overlaps: list[tuple[int, str, list[str]]] = []
    reviewed: set[int] = set()
    own = own_pr_number()
    # A re-run or dispatch checks out the pull request's head commit, so the commit
    # itself identifies the run's own PR when neither ref does (repo-standards #98).
    code, out = _git(root, "rev-parse", "HEAD")
    own_sha = out.strip() if code == 0 else ""
    try:
        for pr in _forgejo_pages(api, f"/repos/{repo}/pulls?state=open", token):
            head = (pr.get("head") or {}).get("ref", "?")
            own_pr = pr.get("number") == own or (
                bool(own_sha) and (pr.get("head") or {}).get("sha") == own_sha
            )
            if own_pr or head == branch:
                reviewed |= reviewed_overlaps(pr.get("body"))
            # Own PR, or one stacked on this branch: already coordinated with it.
            if own_pr or branch in (head, (pr.get("base") or {}).get("ref")):
                continue
            touched = {
                f.get("filename")
                for f in _forgejo_pages(api, f"/repos/{repo}/pulls/{pr['number']}/files", token)
                if f.get("filename")
            }
            shared = sorted(files & touched)
            if shared:
                overlaps.append((pr["number"], head, shared))
    except (urllib.error.URLError, OSError, ValueError, KeyError) as exc:
        return [], f"Forgejo API unavailable ({exc}) — open PRs NOT checked", set()
    return overlaps, "", reviewed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--root", default=".")
    parser.add_argument("--branch", default=None, help="default: current branch")
    parser.add_argument("--base", default="origin/main")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)

    root = Path(args.root).resolve()
    branch = args.branch
    if branch is None:
        code, out = _git(root, "rev-parse", "--abbrev-ref", "HEAD")
        branch = out.strip() if code == 0 else "HEAD"

    ref = resolve_ref(root, branch)  # git operations; `branch` stays the PR head name
    files = changed_files(root, args.base, ref)
    print(f"branch {branch} vs {args.base}: {len(files)} file(s) changed")

    problems: list[str] = []

    # "Already landed" is meaningless when the branch IS the base: on `main`,
    # `git cherry origin/main main` reports nothing unmerged by definition, so the
    # check fired on the default branch and turned the gate red on `main` while
    # passing in the feature worktree. A guard must be evaluated where it runs.
    _, head_sha = _git(root, "rev-parse", ref)
    _, base_sha = _git(root, "rev-parse", args.base)
    is_base = bool(head_sha.strip()) and head_sha.strip() == base_sha.strip()

    if not is_base and already_landed(root, args.base, ref):
        problems.append(
            f"{branch} has no patches absent from {args.base} — its work is already "
            "landed. Merging changes nothing; re-doing the work is waste."
        )
    if not files:
        print("  no changed files: nothing to overlap")

    # Local branch overlap is ADVISORY, not a failure. `git cherry` reports a
    # squash-merged branch as unmerged, because a squash rewrites the patch-id —
    # so a clone accumulates stale branches that look like active work. Nine of
    # them fired on this repository's first run, all long since landed. A check
    # that cries wolf on every run is a check people learn to ignore, which is
    # worse than no check. Open PRs are authoritative because a PR is live by
    # definition.
    advisories: list[str] = []
    for other, shared in local_overlaps(root, args.base, branch, files):
        advisories.append(
            f"local branch {other} looks unmerged and touches {len(shared)} of the "
            f"same file(s): {shared[:5]}"
        )

    remotes, note, reviewed = remote_overlaps(root, branch, files)
    for number, head, shared in remotes:
        if number in reviewed:
            advisories.append(
                f"open PR #{number} ({head}) touches {len(shared)} of the same file(s): "
                f"{shared[:5]} — acknowledged by Overlap-reviewed in this PR"
            )
            continue
        problems.append(
            f"open PR #{number} ({head}) touches {len(shared)} of the same file(s): "
            f"{shared[:5]}"
        )
    if note:
        print(f"  {note}", file=sys.stderr)

    if advisories:
        print("\noverlaps that do not block (advisory):")
        for advisory in advisories:
            print(f"  - {advisory}")

    if problems:
        print("\npre-flight found overlapping work:")
        for problem in problems:
            print(f"  - {problem}")
        print(
            "\nCoordinate before merging: the other work may already cover this, or "
            "may need rebasing first. Once reviewed, add `Overlap-reviewed: #N` to "
            "this PR's description and re-run."
        )
        return 1 if args.check else 0

    print("  no blocking overlap found")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
