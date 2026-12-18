<!-- Managed by harkers/repo-standards at revision dc663a21. Use .repo-standards.yml overrides instead of editing this header away. -->

# Build Assurance Standard

This standard defines which assurance controls must produce machine-verifiable evidence before a build may reach `PR_READY` or `DONE` in a managed repository, and it fixes the fail-closed behaviour for controls that cannot run. It does not mandate tooling: reference scanners and tools are replaceable defaults, and a repository may substitute an equivalent implementation without changing the required outcome or evidence.

## Control taxonomy

| Control ID | Name | Scope | Severity of failure |
| --- | --- | --- | --- |
| `RS-BUILD-001` | Canonical verification gate | Every implementation-capable repository | `BLOCKING` |
| `RS-BUILD-002` | Completion evidence | Every build reaching `PR_READY` / `DONE` | `BLOCKING` |
| `RS-BUILD-003` | Efficient, impact-aware verification | Every implementation-capable repository | `BLOCKING` |
| `RS-SEC-001` | Secret detection | Every applicable source change | `BLOCKING` |
| `RS-SEC-002` | Software Bill of Materials | Every releasable software build | `BLOCKING` |
| `RS-SEC-003` | Vulnerability detection | Every applicable releasable build | `BLOCKING` |
| `RS-SEC-004` | Static application security testing | Applicable application source | `BLOCKING` |
| `RS-SEC-005` | Container / infrastructure assurance | Repositories producing containers or infrastructure definitions | `PROFILE_CONDITIONAL` |
| `RS-SEC-006` | Finding escalation and issue creation | Findings meeting the configured escalation threshold | `PROFILE_CONDITIONAL` |

A `BLOCKING` control prevents `PR_READY` / `DONE` while its status is `FAIL` or `BLOCKED`. A `PROFILE_CONDITIONAL` control is required only for the profiles that list it; outside those profiles it resolves to `NOT_APPLICABLE` with a recorded reason.

## RS-BUILD-001 — Canonical verification gate

Every implementation-capable repository SHOULD expose exactly one canonical verification entrypoint. The entrypoint MUST orchestrate, as applicable to the repository's profile:

- formatting checks;
- lint;
- type checking;
- unit tests;
- integration tests;
- secret detection;
- static application security testing (SAST);
- SBOM generation;
- vulnerability scanning;
- artifact validation.

`just verify` is the preferred interface. An equivalent repository-specific entrypoint MAY be used where justified, provided it is documented as the canonical gate. Agents SHOULD call that entrypoint instead of inventing their own sequence of checks.

Run resource-intensive controls through the approved execution route described in the [Infrastructure Discovery Standard](infrastructure-discovery.md). Keep compilation caches on the execution host’s internal storage.

## RS-BUILD-002 — Completion evidence

A build MUST NOT transition to `PR_READY` or `DONE` on prose alone. Every `REQUIRED` control MUST emit a `Verification Evidence Packet` conforming to `schemas/verification-evidence.schema.json`. Each control result carries exactly one status from the enum `PASS`, `WARN`, `FAIL`, `BLOCKED`, `NOT_APPLICABLE`, and blocking failures MUST be represented in the packet together with any tracked finding references.

If a required tool is unavailable, the resulting state MUST be `BLOCKED_TOOLING` and MUST record `missing_control` and `missing_tool`. If a blocking finding requires a durable issue and issue creation cannot be completed, the resulting state MUST be `BLOCKED_FINDING_TRACKING`. `tool unavailable` MUST never be translated to `PASS`.

Prohibited:

```text
"Grype was unavailable, but the dependency changes look safe, so this is DONE."
```

Expected:

```text
status = BLOCKED_TOOLING
missing_control = vulnerability_scan
missing_tool = grype
```

## RS-BUILD-003 — Efficient, impact-aware verification

CI workflows MUST avoid running suites that cannot be affected by a change, using explicit path or impact rules. Test selection MUST fall back to the full regression suite when impact is uncertain or a change touches a dependency lockfile, shared dependency, or security-sensitive input. Full regression MUST run at integration points (including pushes to the main branch) and releases.

Where supported, workflows MUST reuse compilation, dependency, toolchain, and scanner-install caches, including package registries and build outputs (for example, Cargo's registry and `target/`) and C/C++ build caches. Cache keys MUST include the relevant lockfiles and toolchain or pinned tool versions. Workflows MUST cancel superseded runs for the same ref.

Conditional execution MUST preserve stable required-check reporting: every required context MUST report, through an always-running gate or a stable-name job that reports success only when its work is legitimately skipped. Impact rules MUST NOT suppress applicable security controls. Optimisation MUST NOT weaken tests, bypass enforced controls, or report success when required work was not completed.

## Profile applicability

Controls MUST be selected by repository profile rather than blindly enabled everywhere. The baseline profiles and their required control lists are:

```yaml
profiles:
  library:
    requires:
      - tests
      - lint
      - secret_detection
      - sast
      - sbom
      - vulnerability_scan

  service:
    requires:
      - tests
      - lint
      - secret_detection
      - sast
      - sbom
      - vulnerability_scan
      - container_scan

  infrastructure:
    requires:
      - secret_detection
      - infrastructure_scan
      - policy_validation

  documentation:
    requires:
      - markdown_lint
      - link_check
      - secret_detection
```

A control omitted from a profile's required list resolves to `NOT_APPLICABLE` for that repository and MUST record the reason in the evidence packet. Profiles MAY be extended through `.repo-standards.yml` without silently weakening centrally required controls; any deliberate exclusion MUST be explicit and auditable.

## Producers

Every control that a profile REQUIRES must be satisfiable. A *producer* is the
command that runs a control and writes its raw report; the canonical registry is
`tools/producers.py`, and the gate resolves one producer per required control of
the selected profile before it runs anything.

Each control has exactly one of two natures:

1. **Shipped producer.** A reference command the standard provides. A consumer
   may override it with `assurance.producers.<control>` in `.repo-standards.yml`
   or with `--control <control>=<command>` for a single run.
2. **Consumer-supplied.** No universal command can exist because the operation
   is repository-specific (`tests`, `lint`, `policy_validation`,
   `container_scan`). The repository declares its command in
   `.repo-standards.yml`:

   ```yaml
   assurance:
     producers:
       policy_validation: "python3 tools/validate_todo.py"
       tests: "pytest tests -q"
   ```

Rules:

1. A required control with no producer is recorded `BLOCKED` with the control
   name and the remediation, never omitted. Omission is indistinguishable from
   "never required", which is the ambiguity this section removes.
2. `BLOCKED` for a missing producer and `BLOCKED` for a missing tool are
   distinct: the first names the configuration to add, the second names the
   binary to install.
3. Adding a control to a profile without giving it a shipped producer or a
   documented remediation is a defect, and `tests/test_producers.py` fails on it
   for every profile.
4. A control that is satisfied by the gate itself rather than by a producer
   (`RS-BUILD-002` is validated by the gate's own `validate-evidence` step)
   records that reason explicitly, so it does not read as a missing tool.

5. A shipped producer that runs a managed script (`SHIPPED_SCRIPTS` in
   `tools/producers.py`) must reach every repository whose baseline requires
   the control. The sync selects such scripts by baseline
   (`baseline_components` in `sync/managed-files.yml`), whatever the
   repository's profile; a missing script is `BLOCKED` naming the script.

### Paired documentation reports in lint

Any `lint` producer can include documentation results, including in the library
and service profiles. Write a JSON object to `{artifact}` with exactly two keys,
`markdown_lint` and `link_check`, each containing the matching
`repo-standards/doc-check/v1` report from `tools/doc_checks.py`.

The pair reports each empty link target as a separate occurrence. Shared file
diagnostics and same-line references to the same canonical target each appear
once per rule and source location.

If documentation is blocked and all other lint checks succeed, the producer can
exit `77` (`EX_SKIP`). An exit of `0` or `77` with a blocked report yields
`BLOCKED` unless a report or its findings already warrant `FAIL`. Exit `77`
without a blocked report yields `FAIL`. Return a different nonzero exit code
for an independent lint failure, even when a documentation check is blocked.
With any other output format, the command exit status decides the result.

### Documentation producers

`markdown_lint` and `link_check` are shipped (`tools/doc_checks.py`, a managed
file for the `documentation` baseline): Python standard library only, offline
and deterministic, so a documentation repository needs no declaration. Python
rather than Rust is a recorded exception (`docs/adr/ADR-0003-doc-checks-python.md`).

- **Scope:** tracked `*.md` files (`git ls-files`), except files the sync
  manages, recognised only by the exact managed marker as the first line (or
  first line of front matter), and `.repo-standards/`; vendored, generated or
  tool-cache directories at the repository root only (`node_modules`,
  `vendor`, `dist`, `build`, `target` and the like) and known test-data paths
  (`tests/fixtures/`); and any `--exclude GLOB`. A repository's own files in
  `.github/`, `agents/` or `docs/process/` are checked.
- **Nothing skipped silently:** a symlinked file is never followed or read (a
  warning finding); a file that is not UTF-8, larger than 8 MiB or with a line
  over 100,000 characters is an error and counts as checked; an unterminated
  `<!--` is an error and the text after it is still checked; front matter is
  recognised only when line 1 is `---` or `+++` and a closer follows within
  200 YAML- or TOML-like lines. Every scan is linear in its input, and every
  path and message in the report and log has control characters removed.
- **Not a vacuous pass:** with no Markdown left to check, both controls are
  `BLOCKED` with the reason; the repository is on the wrong baseline, or
  records an `assurance.controls` override with a reason.
- **Severity:** `error` blocks (packet severity `high`, so the control fails),
  `warning` reports `WARN` (`medium`), `info` is recorded (`low`).

| Control | Rule | Severity | Catches |
| --- | --- | --- | --- |
| `markdown_lint` | `fence-unclosed` | error | a code fence never closed: the rest of the file renders as code |
| `markdown_lint` | `table-delimiter` | error | delimiter row cell count differs from the header: no table renders |
| `markdown_lint` | `table-extra-cells` | error | a row with more cells than the header (GFM drops them; an unescaped `\|` in a code span splits a cell) |
| `markdown_lint` | `link-empty-target` | error | `[text]()` or `[text](<>)` |
| `markdown_lint` | `table-missing-cells` | warning | a row with fewer cells, including a lazy text line absorbed into the table |
| `markdown_lint` | `heading-skip` | warning | a heading level skipped (H1 to H3) |
| `markdown_lint` | `heading-duplicate-h1` | warning | a second H1 |
| `markdown_lint` | `list-tab-indent` | warning | a list item indented with a tab |
| `markdown_lint` | `comment-unclosed` | error | an HTML comment never closed: the rest of the file would be hidden |
| both | `file-encoding` | error | a file that is not UTF-8 or cannot be read |
| both | `file-too-large`, `line-too-long` | error | a file or line over the size limits, so it cannot be checked |
| both | `file-symlink` | warning | a symlinked file: never followed or read |
| `markdown_lint` | `final-newline` | info | no newline at the end of the file |
| `link_check` | `link-missing-file` | error | a relative, root-relative (`/x`) or Zola (`@/x`) link to a path not in the repository (exact case) |
| `link_check` | `link-missing-anchor` | error | `#anchor` not a heading (forge or static-site slug), `{#id}` or HTML `id`/`name` in the target file |
| `link_check` | `link-undefined-reference` | error | a reference label used in a file but defined only in another one |
| `link_check` | `link-literal-reference` | info | `[text][label]` defined nowhere: CommonMark renders it as literal text (regex text such as `[A-Z][0-9]`) |
| `link_check` | `link-symlink-target` | error | an anchor into a symlinked file, which is never read, so it cannot be confirmed |
| `link_check` | `link-outside-repository` | warning | a relative link that leaves the repository: not checkable offline |

Trailing whitespace is deliberately not a rule. External links (any URL
scheme, or `//host`) are listed in the report as unchecked and never fetched,
so a remote outage cannot change a verification result; template targets
(`{{ ... }}`) are listed likewise. Links in code and HTML comments are ignored.
A repository narrows the scope or switches a rule off by declaring the shipped
command with options, which the packet records:

```yaml
assurance:
  producers:
    markdown_lint: 'python3 -I tools/doc_checks.py markdown-lint --exclude "drafts/*" --disable heading-duplicate-h1 --output "{artifact}"'
```

The reference producer for `infrastructure_scan` is Trivy config scanning
(`trivy config`), covering IaC and configuration definitions. A repository that
produces containers instead of infrastructure definitions declares a
`container_scan` producer that names its image.

## Exceptions and waivers

An exception records a time-bounded, attributable acceptance of a specific control finding. The machine-readable waiver record referenced by the evidence schema is:

```yaml
exception:
  id: EXC-2026-014
  control: RS-SEC-003
  scope: "grype finding GHSA-xxxx in requirements.lock"
  justification: "not reachable from any entrypoint; tracked by harkers/workhub#123"
  approved_by: <issue-or-PR-url>
  expires: 2026-12-31
```

Rules:

1. Every exception MUST have an `id`, `justification`, `approved_by` and `expires`.
2. An expired exception is treated as if absent.
3. Exceptions are recorded in the Verification Evidence Packet, never in agent prose alone.

## Policy versus reference implementation

This standard defines outcomes and evidence requirements, not tools. Reference tooling is a replaceable default: a repository MAY substitute an equivalent implementation, provided the required outcome and the evidence it produces are unchanged.

Example:

- Policy: every releasable build MUST generate a machine-readable SBOM.
- Reference implementation: Syft producing CycloneDX JSON or SPDX JSON.

Swapping Syft for another SBOM generator does not change the control; dropping the machine-readable SBOM outcome does.

## Agent obligations

Builders MUST:

1. discover the repository profile and required assurance controls before implementation completion;
2. use the canonical verification entrypoint when available;
3. run all required controls;
4. preserve deterministic evidence;
5. never translate `tool unavailable` into `PASS`;
6. never mark a task complete while a blocking control is `FAIL` or `BLOCKED`;
7. expose findings to the reviewer rather than suppressing them;
8. automatically create or update the appropriate structured issue for findings meeting the configured escalation threshold;
9. deduplicate findings using a stable fingerprint rather than repeatedly opening equivalent issues;
10. link tracked findings back into the completion/verification evidence;
11. record any approved exception/waiver explicitly;
12. run `git diff --check` and inspect repository state before the completion claim;
13. include remote CI status when a draft PR exists.

### Local equivalence for the CI gate

Some repositories cannot run hosted CI: an Actions spending limit or quota, a policy decision not to
send a repository to a third-party runner, or an air-gapped environment. That absence MUST NOT be
treated as a pass, and MUST NOT be satisfied by deleting controls from the workflow.

A repository in that position MAY satisfy the gate by **running the same workflow steps locally**,
against the same tree, and recording that run as the CI evidence:

```bash
python3 tools/offline_ci.py --root .
```

`tools/offline_ci.py` extracts each step of `.forgejo/workflows/validate.yml` and executes it
verbatim. It does not reimplement any control, so the local gate cannot silently drift from the
hosted one.

Conditions on accepting local equivalence as the gate:

- the **same workflow file** is executed, unmodified — editing a workflow to make it locally
  runnable is a gate bypass, not an optimisation;
- every step that executes MUST pass; a single failure blocks the gate, exactly as hosted;
- **skipped steps are declared, not assumed.** Steps using `uses:` and steps needing the network
  cannot run offline. The tool reports each skip and states they are not evidence. A skip is
  acceptable only when the repository records why that control is satisfied another way;
- the local run is recorded in the completion evidence with the command and its output, so the
  evidence shows *what was run*, not merely that something was;
- limitations are stated: hosted-runner specifics (OS image, package versions, services) are not
  reproduced, so a local pass is strong evidence rather than proof of a hosted pass.

`--fail-on-skip` makes any skip a failure, for repositories with no acceptable skips. A per-step
timeout is applied by default so a hanging control cannot hang the gate indefinitely.

Where remote CI *is* available it remains the primary gate; this is a declared substitute, not a
replacement. The rationale for not running remote CI — budget, quota or policy — belongs in
repository override configuration, recorded against a linked issue.

### Re-runnable CI workflows

Forgejo 17.0.2 reruns Actions natively. `POST /api/v1/repos/{owner}/{repo}/actions/runs/{run}/rerun`
reruns a whole workflow and `POST .../actions/jobs/{job_id}/rerun` reruns one job; both answer 204,
and the job call increments the attempt. `{run}` is the internal `action_run.id` from
`/actions/runs`, not the run number shown in the web UI and not the task id from `/actions/tasks` —
a wrong id returns 404. The job-level call is refused with 400 `job is still running` while the job
row is stale at waiting/running, so recovery targets failed and cancelled jobs only.

Use them under the existing transient-retry rule: at most one automatic retry, for a recognised
transient failure only, only when no code has changed since the last run of that exact head SHA,
never to retry a failing test. Record the run id, the classification and the actor.

Every CI workflow triggered by `push` or `pull_request` (for example `validate.yml`,
`verify.yml`) SHOULD still declare `workflow_dispatch`, so a human can re-execute a gate on a ref.
It is no longer the only API route: the empty-commit and close-and-reopen workarounds are obsolete.
Release workflows triggered only by tags are exempt.

## Lifecycle integration

Target lifecycle:

```text
issue
  -> specification
  -> implementation plan
  -> READY
  -> implementation
  -> task validation
  -> unit/integration tests
  -> secret detection
  -> SAST
  -> SBOM generation
  -> vulnerability scan
  -> profile-specific assurance checks
  -> classify findings
  -> create/update deduplicated finding issues where required
  -> atomic commit
  -> draft PR
  -> CI
  -> independent review
  -> evidence verification
  -> fix/re-review loop if needed
  -> completion packet
  -> PR_READY
  -> DONE
```

Some checks may run earlier or in parallel; this describes required gates, not mandatory serial execution.

## Change log

| Version | Change | Date |
| --- | --- | --- |
| 1 | initial issue #2 implementation | 2026-10-04 |
| 1 | `markdown_lint` and `link_check` shipped (`tools/doc_checks.py`); baseline-selected managed scripts | 2026-12-02 |
