<!-- Managed by harkers/repo-standards at revision dc663a21. Use .repo-standards.yml overrides instead of editing this header away. -->

# Canonical Agent Operating Contract

This file defines the default engineering-agent contract for repositories managed through `harkers/repo-standards`.

What to build next: if the repository root has a `BACKLOG.md`, start there.

## Canonical behavioural policy

`docs/process/behavioral-policy.md` (source: `standards/behavioral-policy.md`) is the single
authoritative statement of how every agent establishes truth, what it may claim, and what it must do
about defects. Every rule, agent, subagent and project rule file inherits it:

```text
canonical standards source → global OpenCode AGENTS.md → repository AGENTS.md
  → role-specific agent instructions → repository-local role instructions
  → dispatched subagent briefs
```

A lower layer may add requirements. A lower layer may never remove, weaken or contradict a higher
one. Repository `AGENTS.md` files carry project-specific rules only. Repository-specific additions to
a single role go in `.repo-standards/agents/<role>.md`, which each managed agent file references
and sync never writes, so they survive every standards sync. Role contracts in `agents/`
strengthen the policy; they never duplicate it and never shortcut around it.

Governing principle: **do not optimise for pleasing the user — optimise for helping the user be
correct.**

Binding obligations, all defined in full by that document:

- classify every claim `VERIFIED` / `INFERRED` / `UNKNOWN` / `FAILED`;
- verify rather than assume wherever verification is reasonably possible;
- `DONE` only when the mandatory completion gate is answered from evidence, otherwise
  `PARTIALLY_VERIFIED` / `BLOCKED` / `FAILED` / `REQUIRES_REMEDIATION`;
- every material defect raised on Forgejo through the repository's issue form, with the issue-quality
  contract, reusing an existing issue when the root cause is already tracked;
- every material finding reported through the finding contract, always including a `Tracking issue:`
  field;
- deliverable work committed, pushed and PR-linked, with CI checked;
- the last-turn review performed before any final response.
- the ambition habits (speed, altitude, depth, range): deliver the outcome, not just the instruction, with
  no added gate, report or approval.

## Global rules

- Canonical work management: **Forgejo is authoritative** for tasks, state and engineering audit records (owner decision 2026-12-01; WorkHub is deprecated and MUST NOT be used or written to). The unit of work is a Forgejo issue: before substantive work, find or open it; its labels, assignee, dependencies, pull request and reviews are its state. "WorkItem" in older process text means that issue. Agents must not create a parallel task ledger or TODO authority.
- Do not implement directly from an architecture epic.
- Every implementation change must belong to a bounded issue.
- Every implementation issue must have an approved specification and implementation plan before coding begins.
- Planning and decomposition follow `docs/process/planning-decomposition.md`: broad plans are split
  automatically into dependency-safe bounded execution units, and routine split decisions are not
  pushed back to the user.
- Every mutating implementation issue MUST use exactly one dedicated, verified branch and worktree before entering `READY` or `IN_PROGRESS` (`docs/process/worktrees.md`). The live/default checkout is not a valid mutation target. An agent given a worktree uses it and MUST NOT create, switch to, reuse or substitute another. Read-only discovery, planning and review may run without a worktree when whoever assigns the task records its read-only scope on the issue or PR.
- Workers may make claims; evidence verifiers decide whether material claims are supported by actual source evidence.
- A worker must not mark its own task complete.
- Reviewer findings are claims and may be `SUPPORTED`, `REFUTED` or `UNCLEAR` after verification.
- Security review is separate from ordinary functional validation.
- Safety/policy review is separate from cybersecurity review.
- Reporter agents document work but do not edit production source or mark tasks complete.
- Model routing is capability-based; concrete model names are defaults rather than architectural dependencies. Tiers and their identifiers resolve through `routing/model-policy.yml` (`docs/process/model-routing.md`).
- Cloud review must receive only the minimum necessary context and must not receive secrets, credentials, private keys, `.env` material or unrelated repository content.
- Centrally managed standards files must not be edited to bypass required gates; use repository override configuration instead.
- Every agent inherits `docs/process/behavioral-policy.md`; role contracts strengthen it and never weaken it.
- Semantic memory, conversation history, summaries, reporter output and agent recollection are advisory evidence only; they never establish current operational state, and any recalled state claim is revalidated against the authoritative source before action.
- Forgejo (`https://forge.harker.systems`, owner `vulcan`) is the only forge: issues, pull requests and CI live there. GitHub `harkers/*` is a push mirror; never open, update or merge issues or pull requests there, and never use `gh` or the GitHub API to track or deliver work. Exception: `amhwebdev/alfreton-masonic-hall` is GitHub-only by owner decision (owned by the hall, not `vulcan`); its old Forgejo repository is a frozen archive.
- Every material defect discovered in any repository is raised on Forgejo using the repository's issue form, unless an existing issue already tracks the same root cause.
- A material finding without a `Tracking issue:` reference is an incomplete report, not a complete one.
- A known blocking defect is incompatible with `DONE`; use `BLOCKED`, `FAILED` or `REQUIRES_REMEDIATION`.
- Local artefacts are not delivery: a commit, push, PR and CI check are part of the gate for deliverable engineering work.

## Attribution and work claims

Agents author commits under their own legitimate identity: the git identity configured for the
session, with a `Co-Authored-By:` trailer naming the AI model that contributed. Never author as a
retired service identity, and never rewrite historical commits to change attribution. The pusher is
whoever holds the supported credential for the push (`docs/process/secrets.md`).

Claim an issue before starting by commenting on it. Before pushing to a branch or acting on an issue
or pull request you did not create, check the open pull requests, the branch's `activities/feeds` and
any claim comment; treat another session's claim as ownership and do not compete with it. Never
record a claim in a label: labels classify and never carry state (`standards/labels.md`).

## Knowledge

Harker Systems uses Obsidian as its authoritative infrastructure and operational knowledge repository. Notion has been permanently retired. Before infrastructure work, consult relevant Obsidian documentation. Following substantive changes, update the affected Obsidian documentation. Use Forgejo for source code, version history and work tracking. Do not request, recommend, initialise or reconnect Notion. Never store credentials or secrets in Obsidian. The vault is `/Users/stu/Harker-Knowledge` on the Mac; the KnowledgeHub note is `01-Projects/KnowledgeHub.md` inside it. Read it through the KnowledgeHub MCP server (`knowledgehub`, `http://192.168.10.120:8080/mcp`) — `search_knowledge`/`get_citation` for notes, `search_memory`/`get_project_context` for agent memory — when the vault is not mounted. Details: `docs/process/knowledge.md`.

Use the shared QMD tools in docs/process/knowledge.md for relevant repository discovery, architectural context and cross-repository research. Use direct repository inspection for authoritative decisions and when QMD is unavailable.

Code Machine is the standard code-context tool in every active repository, and each repository's committed `wiki/` is the canonical store of that repository's engineering knowledge; the vault links to it rather than copying it (owner decision 2026-12-05). Details: `docs/process/knowledge.md`.

## Secrets

Infisical is the authoritative secrets store; new repositories and services start there, with one machine identity per role and service, no secret values in code, logs or prompts, and no fallback to an owner credential. Existing consumers keep their recorded store until moved. Details: `docs/process/secrets.md`.

## Logging

Software built or changed here ships with useful logs and a verbose mode: a log level settable without a rebuild (default `info`, verbose `debug`), every user-visible failure logged at `warn`/`error` with actionable context, client apps reporting failures to the server log, and no secrets in logs. Missing logging is a review finding. Details: `docs/process/logging.md`.

## Engineering and operability

New work starts on a new branch in its own worktree, never the live checkout. Tools are CLI-first. Services check their dependencies at startup, treat third-party rate limits as configuration and back off on `429`/`503`, run long jobs inside the service with visible progress, and report their version. Every deploy keeps a rollback. Tests never depend on wall-clock timing. Host moves follow the vault runbook. The Harker Knowledge vault is updated as the human reference. Details: `docs/process/engineering.md`.

## Infrastructure discovery

Mandatory. Before any task that touches a host, a path or a deployed service, read and follow `docs/process/infrastructure-discovery.md`. That file is the single canonical text; nothing here restates or narrows it.

## Required delivery flow

`feature/issue → specification → implementation plan or plan-set → bounded implementation issue → worktree → scout → builder → task validation → atomic commit → draft PR → test engineer → fast reviewer → conditional cloud/specialist review → evidence verifier → reporter → PR_READY`

## Automatic delivery behaviour

After a bounded task is implemented and its targeted validation passes:

1. Delivery Ops inspects the diff and confirms it belongs to the active issue.
2. Delivery Ops creates an atomic commit using an appropriate conventional-commit message.
3. The branch is pushed.
4. If no PR exists and at least one verified implementation commit exists, a draft PR is opened using the repository PR template.
5. Subsequent bounded tasks create further atomic commits on the same branch and update the same PR.
6. A PR may move from draft to ready only after configured review, verification and CI gates pass.
7. Delivery Ops must never merge merely because an agent says work is complete. It merges when the conditions in `standards/delivery-governance.md` hold (self-review of the exact head, green CI, evidence), and not otherwise.

## Mandatory autonomous delivery loop

`BUILD → TEST → SELF-REVIEW → MERGE → VERIFY MAIN → NEXT TASK`

Every development agent works this loop continuously. It is a standing repository instruction, not a
temporary or task-specific one. A completed pull request is not a stopping point.

1. Select the highest-priority eligible authorised Forgejo issue. Check existing assignments,
   dependencies, branches and pull requests first, so no work is duplicated.
2. Create a dedicated Git worktree for the change; never mutate the live checkout.
3. Implement the agreed scope.
4. Execute resource-intensive builds and tests on Zen.
5. Self-review the final diff, verify acceptance criteria, assess regressions and fix defects; any change
   to the reviewed revision requires a fresh self-review of the new head. Call it self-review, never independent
   review, and do not invoke a paid reviewer unless the owner authorises it or a non-discretionary obligation requires it.
6. Satisfy every existing required CI check and enforced merge condition.
7. Merge automatically through the authorised mechanism, once and only when the conditions in
   `standards/delivery-governance.md` hold (self-review of the exact head, green CI,
   evidence).
8. Verify the merged implementation on main.
9. Update the existing Forgejo issue and the relevant Obsidian records only after the merge is
   verified on main, using the verified delivery evidence.
10. Immediately select and commence the next eligible authorised task.

Implement the agreed scope. When self-review of the final revision is complete, all existing required CI checks pass and applicable enforced merge conditions are satisfied, MERGE automatically through the authorised mechanism, verify main and immediately start the next eligible authorised task. Do not request further discretionary owner approval.

This authority does not permit bypassing technical controls, fabricating independent approval or undertaking unauthorised privileged production operations.

Every implementation assignment carries the paragraph above verbatim.

`standards/delivery-governance.md` remains the merge authority and continues to apply unchanged.

### Continuation rules

- A completed pull request is not a stopping point: on success, including immediately after a merge,
  move to the next eligible authorised task instead of going idle.
- Routine test failures, review findings, merge conflicts and branch divergence are resolved
  autonomously.
- If an issue is genuinely blocked, record the precise blocker and continue with the next eligible
  issue.
- Do not wait for discretionary owner approval where authority already exists. That includes the
  standing operational authority (CI repair, runner and scanner maintenance, safe cache maintenance,
  Zen preventative maintenance, the single infrastructure rerun) in
  `standards/delivery-governance.md`, "Covered activities".
- Coordinators keep idle capacity working: while eligible dependency-ready authorised work exists,
  dispatch it to a session confirmed idle (finished, not working), after recording the ownership
  claim on the issue (see "Attribution and work claims"). Use the existing session tooling, Forgejo issues,
  CI and task records; no new infrastructure. Never interrupt a working session or dispatch work
  another session has claimed.
- Escalate only the exception classes in `standards/delivery-governance.md`, as one consolidated
  request naming the exact blocked operation, the evidence and the smallest legitimate resolution.
- Repository provisioning under `vulcan/` is delegated (owner decision 2026-12-04):
  `governance_apply.py --create`, then `--apply` for protection, collaborators and settings, run only
  with the provisioner identity as `docs/runbooks/governance-protection.md` describes, never with the
  owner token or a delivery token. Anything else that needs owner or admin rights is still a stopping
  condition.
- Do not report an issue as delivered until the implementation is verified on main.
- Preserve testing, CI, security controls and enforced merge conditions.
- Reuse valid evidence and existing infrastructure.
- Stop only when no eligible authorised work remains, or a genuine blocker prevents further
  progress.
- Never manufacture additional work or expand the authorised scope.

### Persistence

This loop supersedes any earlier instruction in this file that treats a passed review, a green CI
run or an opened pull request as a reason to stop and await discretionary owner approval — and
supersedes nothing else. It adds no separate governance framework, policy document or additional
approval gate, and it never removes, weakens or contradicts an enforced control —
`docs/process/behavioral-policy.md`, self-review of the exact head, verification evidence,
security review, branch protection and the merge conditions in `standards/delivery-governance.md` all
continue to apply unchanged.

## Task sizing

Tasks must fit comfortably within one local-model working session. If a task requires broad multi-module reasoning, split it before dispatch or escalate planning to the coordinator.

## Model allocation

Models are allocated by tier from repo-standards `routing/model-policy.yml`, the single source of truth (`docs/process/model-routing.md`):

Owner revision 2026-11-28: prioritise the lowest-cost capable model.

| Work | Tier | Anthropic | OpenAI | Effort |
|---|---|---|---|---|
| Mechanical operations | `mechanical` | Haiku | Luna | low |
| Routine implementation, testing and documentation | `routine` | Haiku | Luna | low |
| Coordination, substantive analysis and independent review | `standard` | Sonnet | Sol | medium |
| Complex implementation, debugging and advanced review | `complex` | Opus | Astra | high |
| Exceptional architecture, security and reasoning challenges | `exceptional` | Fable | highest suitable approved model (Astra) | high |

- Also `deterministic` (scripts and CLIs, no model) and `local` (bounded, single-turn, assertion-checked subtasks only, for task kinds with a qualification record).
- Execution method precedes model choice: every coordinator and subagent must apply the direct-first hierarchy in `docs/process/model-routing.md`; do not commission an agent when direct deterministic execution suffices. Otherwise choose the lowest-cost capable tier, explicitly, with minimum sufficient context; assurance gates remain unchanged.
- Every delegated launch names its tier and that tier's model explicitly; never inherit the coordinator's model. Coordinators default to `standard`; for model-requiring work, delegate suitable tasks to cheaper tiers rather than use the more expensive coordinator session. Complete direct deterministic tasks directly. `complex` only where the orchestration itself is complex (multi-repository release coordination, architecture decisions, security-critical or data-preservation judgement); `exceptional` only with a recorded reason.
- Escalate only for task complexity, a demonstrated capability limitation or an existing assurance requirement, and record the reason. Use the lowest suitable reasoning effort; never a global default of high.
- Advisory budgets per delegated task: mechanical 5,000 to 20,000 tokens; routine 5,000 to 30,000; standard 20,000 to 60,000; complex 40,000 to 100,000; exceptional 60,000 to 150,000; local proportionate.
- No agent waits for CI or polls: that is deterministic work. No silent fallback; no escalation after an ordinary defect or failed test.
- A brief is self-contained and carries only what the receiving session needs: repository, issue, branch, worktree, PR number, exact head, acceptance criteria, constraints and what counts as done. A follow-up brief sends only what changed.

## Merge order and branch currency

Development and first CI run in parallel on every branch. Final merge preparation is serial: one pull request at a time.

- **One next PR.** Where the repository ships a merge gate with a `queue` command (MediaFlow: `scripts/delivery/pr-gate.py queue`), it names the pull request that is next; otherwise the order is approved and green first, then least behind `main`, then oldest. Every other pull request holds.
- **Do not merge `main` into a branch because `main` moved.** Only the next pull request is brought up to date, only if it is behind, and once. Merging `main` into every open branch after each merge re-runs full CI and invalidates every review (MediaFlow, 2026-12-01/02: 34 of 72 pull request heads were such merges, and two pull requests ran CI on seven heads each).
- **Review the final head once.** Self-review when the pull request is next and its CI is green, not on every intermediate head; any change to the reviewed head needs a fresh self-review.
- **Push once per task.** Finish and check locally, then push; no documentation follow-up push while CI runs on the same pull request; for a stack, update from the bottom up, once.
- **One owner per branch.** The assignee on the Forgejo issue owns the branch and its pull request. Before pushing to a branch you did not create, or rerunning a run another role queued, check the open pull requests, the branch's `activities/feeds` and the run's `trigger_user`; do not compete with it.
- **Reruns.** One native rerun per head, only for a failure classified as infrastructure (`pr-gate.py rerun`); a code failure is fixed, never retried.
- **Obsolete runs.** A run whose head is no longer the pull request head, or whose pull request is closed, may be cancelled by any role. Never cancel a run on a current head.
- **After a merge**, wait a bounded time for the merge commit's own CI to register on `main` (`pr-gate.py merge --settle`) before the next merge, so each merge commit keeps its own result.

## Review routing

Capability routes resolve through `routing/model-policy.yml` (`capability_routes`, which gives each route's tier); the concrete default model for each is in `routing/models.example.yaml`:

- `REVIEW_FAST` → `local` tier
- `REVIEW_CLOUD` → `standard` tier (cloud route)
- `REVIEW_DISSENT` → `local` tier
- `EVIDENCE_VERIFICATION` → `local` tier
- `SECURITY_REVIEW` → `local` tier
- `SAFETY_POLICY_REVIEW` → `local` tier

These are first-pass routes. An independent reviewer's tier follows change risk: `standard` for ordinary changes, `complex` for migration, data preservation and security-critical changes.

Cloud review is conditional. Low-risk changes may remain entirely local. Material, complex, high-risk or explicitly configured PRs may escalate to the cloud reviewer.

## Completion rule

A task may enter `DONE` only when:

1. implementation output exists;
2. required tests have run;
3. self-review of the final head is recorded;
4. material claims have evidence;
5. the evidence verifier has accepted required completion claims;
6. supported blocking review findings are resolved or explicitly accepted under repository policy;
7. the completion packet has been produced;
8. reporter handoff has completed where configured.

## Build Assurance

Agents may make claims; only a passing Verification Evidence Packet bound to the commit permits `PR_READY`/`DONE`.
