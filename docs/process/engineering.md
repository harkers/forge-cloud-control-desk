<!-- Managed by harkers/repo-standards at revision dc663a21. Use .repo-standards.yml overrides instead of editing this header away. -->

# Engineering and Operability Standard

Owner instruction, 2026-11-06. These rules came out of moving MediaFlow from athena to Zeus VM 221,
where each gap below cost time. This file is the canonical source; `AGENTS.md`, the global Claude
instructions and the Harker Knowledge vault note **Engineering standards** point here. Logging has
its own standard: `docs/process/logging.md`. Verifying hosts, paths and deployed services before
touching them has its own standard: `docs/process/infrastructure-discovery.md`. Secrets and
credentials have their own standard: `docs/process/secrets.md`.

## How work is done

1. **New work, new worktree.** Every change starts on a new branch in its own git worktree. Work
   MUST NOT be done in the live or default checkout, and one worktree serves one piece of work
   (see the worktree rule in `AGENTS.md`). The worktree is removed once its branch is merged.
2. **CLI-first tools.** A tool or service the estate builds exposes each capability through a
   non-interactive command line (flags, exit codes, machine-readable output such as JSON) before
   or alongside any UI, so agents and scripts can drive it. When operating systems and services,
   prefer their CLI or API over a web UI, and record the commands used.
3. **The vault is the human reference.** After a standard, decision or runbook changes, the
   affected Harker Knowledge vault note is updated in the same piece of work
   (`docs/process/knowledge.md`). The vault links to the canonical file here rather than copying it.

## Running software

4. **Startup self-check.** On start, a service MUST check that it can use what it depends on
   (data directories writable, media roots and network mounts readable as the service user,
   credential files present, required binaries runnable) and log each failure at `error` naming
   the path and the error. A missing hard dependency stops startup; a missing optional one is a
   `warn` and the feature is marked unavailable.
5. **External services.** Request rates and concurrency for third-party APIs are configuration
   with documented safe defaults, not constants in code. A `429` or `503` MUST be retried with
   backoff, honouring `Retry-After`, up to a bounded number of attempts, then logged at `warn`.
6. **Long jobs run inside the service.** Work that takes minutes (scans, imports, migrations)
   runs inside the service and reports progress through its API and UI: stage, done, total and
   an estimate. It is safe to stop and re-run. A command-line entry point may start it, but it
   goes through the service rather than running unseen beside it.
7. **Version identity.** Every build carries its version and commit. It is printed by
   `--version`, logged at startup and, for services, returned by a version or health endpoint,
   so what is deployed can be checked without comparing file hashes.

## Delivering software

8. **Every deploy records a rollback.** Before replacing a running version, keep the previous
   binary or image and its config, back up any database it writes, and record the version id
   and the exact rollback command where the deploy is logged (vault note or `DECISIONS.md`).
   After the deploy, check the logs (see the global post-deploy rule).
9. **Tests do not depend on real time.** Tests MUST NOT rely on wall-clock sleeps or machine
   speed for correctness: use paused or fake clocks and explicit synchronisation. A test that
   fails intermittently is quarantined with an issue and a named owner, and fixed rather than
   re-run until green.
10. **Moving a service to another host** follows the vault runbook **Moving a service to another
    host**: user and group ids, share and file permissions tested as the service user, DNS and
    host overrides, firewall rules, absolute paths stored in data, secrets, backups and the
    rollback path, with every host and path verified as `docs/process/infrastructure-discovery.md`
    requires. The move is not done until every file the service needs has been opened as
    the service user on the new host.

## Running commands and automation

Owner standard, 2026-12-06. Use the simplest reliable mechanism:

11. **Native tools for files.** Use the agent's own tools to find, search, read and edit files.
12. **Bash for single-purpose commands:** builds, tests, Git operations and the like.
13. **Python 3 for anything more:** multi-step workflows, API calls, structured data, retries,
    auditing and conditional execution. Prefer the standard library and existing dependencies; add no
    unnecessary package or framework.
14. **Reuse before regenerating.** Use the existing deterministic script instead of writing an
    equivalent command again.
15. **No fragile shell.** Avoid fragile pipelines, unnecessary chaining, hidden errors and blanket
    failure suppression. From Python, call external commands with `subprocess.run()`, an explicit
    argument list, a timeout where one makes sense and a checked return code.
16. **A non-zero exit is read, not assumed.** Distinguish an expected status from a failure. Diagnose
    and correct recoverable failures without waiting to be asked.

Working Bash scripts are not converted wholesale. Refactor a workflow where it demonstrably fails and
the change reduces time, token use or risk, keeping its interface, security controls and independent
review.

## Delivery speed, accuracy and cost

Owner standard, 2026-12-06, for all authorised repositories, existing and future. The aim is the
lowest total delivery cost (model tokens, compute, CI, review rounds, rework, owner time) without
weakening security or independent assurance. These rules add no gate and permit nothing another
standard refuses.

17. **Read incrementally.** Use CodeMachine, existing indexes, repository knowledge, Git diffs and
    targeted reading rather than re-exploring a repository. Check cached knowledge against the source
    that changed (`docs/process/knowledge.md`, including its fallback when search is unavailable).
18. **Routine work is deterministic.** Replace repeated model-driven routine operations with tested,
    reusable tooling where it pays (`docs/process/model-routing.md`).
19. **Cheap checks first.** Run static checks and targeted tests before expensive builds and
    integration tests. Every required check still runs.
20. **Reuse evidence only where policy already allows**, and only while its inputs are equivalent.
    Evidence bound to a commit, and approval of an exact head, are not carried to another.
21. **Build once.** Use compatible incremental compilation and existing caches, run heavy work on the
    build host (Zen), and do not run the same build twice for nothing.
22. **Concurrency follows dependencies:** shared components, migration order and available
    infrastructure. Do not start overlapping work that will conflict and be redone.
23. **CodeMachine in use, not just installed.** Where it applies, check that agents and worktrees
    actually use it, through the existing adoption tasks.
24. **Fix the cause.** A failure that recurs is investigated and corrected in the shared tooling, not
    worked round again where a proportionate permanent fix exists.
25. **Contract first.** Before a material change across components, settle the interfaces, schemas,
    compatibility requirements and acceptance criteria.
26. **Spend model effort where judgement is needed.** Avoid needless agent relays, repeated reasoning
    and excess context (`docs/process/model-routing.md`).
27. **Guard against regression.** Reproduce a defect and add a regression test where practical. Never
    weaken a test to make it pass.
28. **Smallest maintainable solution.** Look for existing functionality first; avoid duplicated logic,
    needless abstraction and dependencies, and speculative features.
29. **Measure with what exists:** delivery lead time, first-pass CI and review success, escaped
    defects, duplicated execution, token consumption, CI use and owner intervention. A measure with no
    source is reported as unavailable, not estimated. No new monitoring platform without a
    demonstrated need.

## Owner intervention and privileged execution

Owner standard, 2026-12-06, for all authorised repositories, agents, coordinators and operational
workflows, with every provider. Owner intervention is an exception to autonomous delivery, not a
routine stage of it. This adds no authority and removes no restriction: what an agent may do is still
set by `docs/process/delivery-governance.md`, and credentials by `docs/process/secrets.md`.
**Automate the operation. Preserve the authority. Eliminate the administrative burden.**

30. **Execution order.** Agents MUST attempt, in order: existing authorised agent permissions; existing
    delegated identities and execution mechanisms; existing approved automation and privileged tooling;
    and only then a consolidated script the owner runs. Agents MUST NOT escalate work an existing
    authorised mechanism can legitimately complete.
31. **The owner's script.** Where owner intervention is technically unavoidable, the agent MUST produce a
    complete script that runs under the owner's authenticated identity; resolves credentials at run time
    from existing approved stores; needs no manual retrieval, copying or editing; checks prerequisites,
    permissions, target environment and expected revisions; checks the required approvals (where the repository's rule still names any)
    and CI results; runs in dependency order; is idempotent and safely resumable; stops safely when an
    enforced prerequisite is not met; offers rollback or recovery; verifies and records the result; and
    never prints, logs or commits a credential value. It MUST NOT contain a plaintext credential or
    grant anything beyond the authorised scope.
32. **One command.** The owner MUST be given one copy-and-paste command wherever technically possible,
    and MUST NOT be left to assemble commands, find credentials or paths, edit configuration, work out
    the order, repeat a decision already given, do routine validation or watch each step. Mandatory
    authenticated confirmations are consolidated as far as existing controls allow; no new
    discretionary prompt is added for something already authorised.
33. **Credentials.** Agents MUST NOT extract the owner's credentials for their own use, impersonate an
    independent reviewer, embed a secret in a script or get round an identity restriction. Where a
    credential is missing, name it, the scope it needs and the supported way to provision it. The one
    exception (owner, 2026-12-07): a step the owner has delegated and the coordinator has assigned to that
    agent, using the owner's access for that step only, each use logged, and never for the agent's own
    use. It permits no impersonation of a reviewer and no secret in a script.
34. **One record.** Outstanding owner actions MUST be kept in one consolidated record, the Guv's
    `state/inbox/` (`vulcan/guv`), and no second ledger; work outside a Guv's projects is filed there
    too. Each entry links the issue it belongs to. Each entry
    states the operation, the evidence of the enforced restriction, why delegated authority is not
    enough, the command, the expected change and how it is verified, and any unavoidable confirmation.
    Compatible actions are grouped into one package that keeps their order and security boundaries;
    the owner is not interrupted one request at a time.
35. **Ready before asking.** Agents MUST finish all preparation first: implementation, tests,
    self-review of the final head, required CI, prerequisite merges and a verified execution path. A script with a
    known prerequisite outstanding MUST be marked pending, not offered as ready. Unrelated authorised
    work continues.
36. **Carry on afterwards.** After the owner runs it, agents MUST verify the state, update the existing
    records, resume the dependent work and move to the next eligible task without asking again. The
    owner's step does not become a new manual coordination point.
37. **Remove repeats.** A recurring owner intervention MUST be examined for safe removal through scoped
    delegation, deterministic automation or approved privileged tooling, and the underlying defect
    corrected with the smallest change. No enforced control or independent assurance is weakened to
    gain autonomy.

## Proportionality

Owner standard, 2026-12-07, across every repository. In his words: "This is a privately
operated homelab, not an enterprise or regulated production environment. Apply proportionate
engineering and security controls accordingly." Reuse existing infrastructure, identities and tooling;
prefer deterministic scripts and simple configuration changes over redesign; add no service, governance
layer, credential broker or approval workflow without a demonstrated material risk. It removes no
review, required check or enforced permission.

## Review

A change that skips one of these rules without a recorded reason is a review finding, graded by
its effect on the person running the software.
