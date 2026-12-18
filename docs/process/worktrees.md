<!-- Managed by harkers/repo-standards at revision dc663a21. Use .repo-standards.yml overrides instead of editing this header away. -->

# Branch and Worktree Standard

Mutating implementation work MUST be isolated from the live/default checkout in one dedicated, verified worktree for the active Forgejo issue.

Read-only discovery, planning and review MAY run without a worktree when whoever assigns the task has recorded its read-only scope on the issue or pull request before it starts. Recorded read-only scope satisfies this gate; runtime mechanical enforcement of read-only behaviour is deferred and is tracked as future work.

## Ownership invariant

One bounded implementation issue owns one branch and one dedicated worktree, held by one agent instance at a time. Different roles may work from the same issue worktree only where they run as the same operating-system account; across accounts nothing is shared on disk: a reviewer reads the pull request or takes its own disposable checkout.

**Claim.** Every mutating claim on an issue, by the scheduled coordinator or by a session taking the task by hand, is the creation of that issue's one claim branch, `issue/<n>`, in a way that fails if it already exists: the forge's branch-create API (only the request that creates it wins), or `git push --force-with-lease=issue/<n>: origin <base>:refs/heads/issue/<n>`. A plain push is not a claim: two plain pushes of the same commit both succeed. After winning, the claimant records on the issue: host, account, worktree path, base revision and instance, then re-reads the record before changing anything. An agent given a claimed worktree consumes it and does not choose another.

**Taking over.** A claim is released only by its holder, by the coordinator or by the owner, recorded on the issue. A stale-looking claim is never taken over silently: without a recorded release, stop and report. The new holder records a new claim record on the same branch.

Before a mutating task may enter `READY` or `IN_PROGRESS`, these MUST be established and recorded on the issue or pull request:

- the issue;
- the repository;
- the worktree path and the host and account that own it;
- the issue branch;
- the base revision;
- successful verification of the above.

Failure to establish or verify any of them MUST fail closed before any mutation.

**Resume.** Resume only a worktree whose latest claim record names this host, account and path, whose branch matches, and whose remote branch head equals the local head or is an ancestor of it. Otherwise stop and report.

The invariant is enforced by this verification and the record on Forgejo, not by runtime sandboxing; runtime mechanical enforcement of read-only behaviour, and of worktree identity at the point of mutation, is not required for
conformance today. Tracking: harkers/repo-standards#42.

## Naming

The claim branch for issue `123` is exactly `issue/123`, for every kind of work, so that the claim is exclusive. The
worktree directory names the issue and may add a slug:

```text
branch:   issue/123
worktree: ../<repo>-wt/issue-123-package-scaffold
```

Branches already open under another name stay valid until they merge or close.

## Creation

After winning the claim, create the worktree from the claimed branch:

```bash
git fetch origin issue/123
git worktree add --track -b issue/123 \
  ../<repo>-wt/issue-123-package-scaffold \
  origin/issue/123
cd ../<repo>-wt/issue-123-package-scaffold
```

Agents MUST NOT create a second worktree for the same issue merely because they are a different role or model.

## Verification

Verification is a gate, not a worker promise. Before every mutating dispatch or handoff, mechanically verify at least:

```bash
git rev-parse --show-toplevel
git branch --show-current
git status --short
pwd
```

The verifier MUST establish that:

- the path itself is the expected Git worktree top level, not merely a directory inside another checkout;
- the worktree belongs to the expected repository;
- the branch corresponds to the active issue;
- the worktree path matches the claim record on the issue;
- the live/default checkout is not the mutation target;
- there are no unexplained modifications at a boundary that requires a clean handoff;
- the specification and plan belong to the same issue;
- allowed mutation scope resolves inside the assigned worktree.

Verification performed earlier in the workflow is not sufficient for a later mutating dispatch: the assigned worktree MUST be re-verified at the boundary where authority is handed to the next worker.

## Isolation rules

- MUST NOT use the live/default checkout for implementation, remediation, test authoring, commit creation or any other repository mutation.
- MUST NOT let one worktree serve multiple unrelated implementation issues.
- MUST NOT create, switch to, reuse or substitute a different worktree after assignment.
- MUST NOT switch the assigned worktree to an unrelated branch.
- MUST NOT mix review fixes from another PR into the active worktree.
- MUST NOT widen filesystem scope beyond the assigned worktree/allowed paths.

### Mechanical enforcement of commit creation

The rule that the live/default checkout is not a mutation target is checkable on its own, so it ships with a guard rather than relying on prompt compliance alone.
`tools/guard_protected_commit.py` refuses a commit that carries staged content while the
current branch is a protected branch (`main` and `master` by default).

```bash
git config core.hooksPath .githooks      # once per clone
```

Scope is deliberately narrow. The guard does **not** verify that a worktree was assigned,
that the branch matches the active issue, or that any other isolation rule was followed;
those need the verification above. It catches only the failure that is cheap to detect and
easy to cause by accident — a mutating command run in the wrong directory, which stages work
into the canonical checkout while appearing to succeed.

A detached HEAD and a protected branch with nothing staged are both permitted: an
`--allow-empty` commit or an amend mutates nothing.

Deliberate repository maintenance opts out explicitly, and the opt-out is reported rather
than silent:

```bash
REPO_STANDARDS_ALLOW_PROTECTED_COMMIT=1 git commit -m "..."
```

Per the canonical policy, a deviation requires repository override configuration recorded
against a linked issue. Editing this standard is not a deviation path.
- MUST NOT delete a worktree until its branch/PR state is understood and any unpushed work is recovered.
- A missing, moved, wrong-branch, wrong-repository or otherwise unverifiable worktree blocks mutating dispatch.

## Handoff

Every mutating agent handoff should carry the stable worktree identity plus the currently verified path, branch and base/result revision. Downstream workers MUST consume that assignment rather than infer a workspace from ambient cwd or scope paths.

Read-only reviewer/verifier roles may inspect the same issue worktree with read-only permissions; a new worktree is not required merely to obtain reviewer independence.

## Overlap pre-flight

Worktree isolation stops two agents sharing a checkout; it does nothing about two agents editing
the same files. Before merging, an agent MUST re-check for overlapping work: another unmerged local
branch, or an open pull request on Forgejo, touching the same files. Checking once when work starts is not
enough — a check that was true twenty minutes ago is not true now.

```bash
FORGEJO_TOKEN=... python3 tools/merge_preflight.py --root . --check   # without the token, open PRs are NOT checked
```

An overlapping open PR blocks the merge until someone has reviewed it. Once reviewed (the other
work does not cover this change, and neither PR will undo the other), record it in this PR's own
description with a line `Overlap-reviewed: #N` (several numbers may follow: `#106, #107`) and
re-run the check. The acknowledged overlap is then reported as advisory; any other overlap still
blocks. Do not close the other PR to get past the check.

## Disk, caches and recovery

Build outputs and package caches belong to the account that uses them and are never shared between roles. A per-worktree build directory is removed with its worktree. Do not create a worktree when the filesystem is nearly full. Before removing or replacing a worktree that holds uncommitted or unpushed work, commit it to `rescue/issue-<n>-<date>` and push it, and record that on the issue; never force-remove first. Stage tracked changes and only those untracked files you have looked at: never push an untracked file that may hold a secret (an `.env`, a key, a credential store); leave it in place and report it.

## Cleanup

A worktree MUST be removed once its work is merged or closed and no unique work remains;
leaving it in place makes finished work look outstanding and has caused agents to re-open
already-merged work.

After merge/closure and after confirming no unique work remains:

```bash
git worktree remove ../<repo>-wt/issue-123-package-scaffold
git worktree prune
```

Cleanup is checkable rather than a matter of remembering:

```bash
python3 tools/worktree_audit.py --root .            # report
python3 tools/worktree_audit.py --root . --check    # non-zero if debris exists
python3 tools/worktree_audit.py --root . --prune    # remove landed worktrees
```

A worktree is removable only when it is **provably landed**: its branch has no
patches absent from the base ref and its tree is clean. Anything else — dirty,
unmerged, detached, or missing from disk — is reported with the reason and left
alone. The rule exists because a leftover worktree makes finished work look
outstanding: agents have re-opened already-merged work after finding one.

Branch deletion follows repository policy and must not occur while a needed PR, recovery path or evidence reference depends on it.
