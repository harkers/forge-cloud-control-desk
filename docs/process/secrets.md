<!-- Managed by harkers/repo-standards at revision dc663a21. Use .repo-standards.yml overrides instead of editing this header away. -->

# Secrets and Credentials Standard

Owner brief, 2026-12-01: **Infisical (`infisical.harker.systems`) is the authoritative secrets store for
Harker Systems infrastructure.** New repositories and services start there. Existing
consumers move one at a time; until a credential has moved, its recorded current store stays in use.
This file is the canonical policy. The credential inventory (names only: owner, consumers, scope, store,
expiry, rotation, status) and the containment runbook are in
[zeus-infra `docs/credential-inventory.md`](https://forge.harker.systems/vulcan/zeus-infra/src/branch/main/docs/credential-inventory.md);
the migration log and where copies sit are in the Harker Knowledge vault
(`02-Infrastructure/Central secrets migration.md`); tracking is
[zeus-infra issue 73](https://forge.harker.systems/vulcan/zeus-infra/issues/73). None of that is copied here.

## Confirmed exposure: contain first

A value seen in model-visible content, a commit, an issue, a log or anywhere public is exposed. Contain it before
anything else: stop using and stop repeating it (never print or test it again to check), record it by name only,
then rotate at the issuer, update Infisical before each delivered copy, prove each consumer, revoke the old value and
confirm it is refused. Rotation and revocation are owner-authorised (`docs/process/delivery-governance.md`); an agent
prepares the exact steps. The steps and tools are in the containment runbook linked above.

## Before a commit

CI scans every pull request (`secret_detection`, and the trusted verifier with the central configuration). To catch
a secret before it enters history, scan the staged change with the same pinned gitleaks and the central
configuration from a repo-standards checkout:

```bash
gitleaks git --pre-commit --staged --redact --no-banner --config <repo-standards>/policy/gitleaks.toml .
```

Exit 0 means no finding; exit 1 means remove the value from the change (and, if it was ever real, rotate it).

## Rules for anything new

1. **No secret in a repository, issue, pull request, log, note, prompt, command argument or image.**
   Record the secret's name and where it lives, never its value.
2. **Machine authentication, one identity per role and service.** Use the workload's own Infisical
   machine identity (OIDC or workload identity where the platform supports it, otherwise Universal Auth
   with short-lived access tokens). Never share an identity between implementer, reviewer, coordinator,
   administrator, runner, deployment and application roles.
3. **Least privilege.** An identity reads only the project it needs, with the organisation role
   `no-access`. The free edition cannot restrict by path, so a separation that matters needs its own
   project.
4. **The bootstrap credential is the only secret held outside Infisical**, in one of three places:
   - an unattended host service: a file readable only by the service account that uses it, placed over a
     protected channel. No interactive Keychain prompt, no owner credential, no world-readable `.env`;
   - CI: a repository-scoped Forgejo Actions secret holding one machine identity's credential, used by
     that repository's jobs only;
   - a tool the owner runs on the Mac: the owner's Keychain (owner decision 2026-10-25).
5. **Prefer an operation to a value.** Where a wrapper can perform the call, the caller (an agent in
   particular) does not receive the credential.
6. **Fail closed.** If Infisical is unreachable or refuses, the operation fails with a clear, non-secret
   message. No persistent or on-disk copy of a fetched secret, and no fallback to another identity, above
   all never to the owner's. A service may hold a value in memory for its own lifetime.
7. **Rotation without code changes**: consumers fetch by name. A service that reads a secret at start-up
   picks up a new value when restarted.
8. **Prove it before retiring the old copy**: the consumer works unattended and after a restart, and an
   unrelated identity is refused.

## Build machines: fetch at each use

Owner request, 2026-12-06 ([issue 249](https://forge.harker.systems/vulcan/repo-standards/issues/249)). One
rule for every machine that builds, tests, reviews or merges with a service credential: **Zen, Ares and the
Mac.** It applies rules 4, 6 and 7 to those machines and adds nothing looser. It is what lets a credential be
rotated on a schedule
([zeus-infra issue 96](https://forge.harker.systems/vulcan/zeus-infra/issues/96)) without a step on each
machine.

1. **Fetch at each use.** A process that needs a secret fetches it from Infisical when it needs it, inside
   that process, and holds it in memory only for that operation. A long-running service may hold a value for
   its own lifetime (rule 6) only if it fetches again when the forge or provider refuses the value.
2. **No stored copy.** The machine holds its own Infisical machine identity (rule 4) and nothing else: no
   role token in a Keychain item, a credential store, a `.env` file, a shell profile, an environment
   variable set at login, a cache directory or a file on disk. A copy goes stale at the next rotation and is
   one more place a token leaks from.
3. **Git over HTTPS through a credential helper.** Git reaches Forgejo with a helper that fetches the role's
   token at use and prints it to git only. No token in a remote address, in `.git/config`, in a global git
   configuration, in `GIT_ASKPASS` scripts holding a value, or in `git credential-store`,
   `git credential-osxkeychain` or any other helper that saves what it is given. The helper:
   - answers `get` only, and ignores `store` and `erase`, so nothing is ever saved;
   - offers the token only for `protocol=https` and the configured Forgejo host, and refuses a request that
     repeats a field;
   - offers the token of the role that machine account holds, and no other role's;
   - fails closed (point 4) and never prompts.

   The reference is `git_credential` in
   [zeus-infra `sfsecrets/sfsecrets.py`](https://forge.harker.systems/vulcan/zeus-infra/src/branch/main/sfsecrets/sfsecrets.py),
   installed on Zen as `sf-secrets git-credential`. A machine uses that tool; it does not write its own.
4. **Fail closed, with one stated error.** When Infisical is unreachable, refuses the identity or does not
   hold the secret, the operation stops, exits non-zero and prints one line that names the tool, the secret
   by name and the reason, and never a value:

       <tool>: cannot fetch <SECRET_NAME> from Infisical (<unreachable | refused: HTTP <status> | not found>); nothing was done

   It does not retry with a cached value, another identity, another store or a prompt. For `sf-secrets` this
   is its existing `Unavailable`, `Denied` and `Config` failures and their exit statuses; a new tool uses the
   same wording.
5. **A rotation needs no step on the machine.** After a secret is replaced in Infisical the next use reads
   the new value. A machine that needs a sync, a restart or an owner command after a rotation does not meet
   this standard.
6. **Checked, not assumed.** Each machine is checked against points 1 to 5 and the result is recorded in the
   credential inventory with the date. Each gap is its own issue. The check is: search the machine for a
   stored role token (Keychain items, git credential stores, configuration and environment), run one
   operation per role, then run it again with Infisical made unreachable and compare the output with point 4.

**State on 2026-12-06 (the inventory is authoritative; this paragraph is removed when the gaps close):** Zen
reads through `sf-secrets` and has no known stored role token. The Mac does not meet points 2, 3 and 5: its
Forgejo access is the owner's `forgejo`/`vulcan` Keychain item (the retired `forgejo-sf-*` role items are gone,
checked 2026-12-18). Ares has not been checked. **Scheduled rotation must not be enabled for a role until
every machine that uses that role meets this section.**

Removing a stored copy, changing a machine's settings and creating a machine's Infisical identity are
execution ("Moving an existing credential" below), not something a pull request to this file does.

## Moving an existing credential

Writing and merging code that uses Infisical is routine. Importing, rotating or revoking a live
credential, or switching a production consumer, is execution and needs the authorisation that
`docs/process/delivery-governance.md` requires for it.

## Forgejo delivery credentials

The Software Factory service identities and their credentials (`sf-agent`, `sf-reviewer`, `sf-coordinator`) are retired
(owner decisions 2026-12-15 and 2026-12-16). On the Mac, agents reach Forgejo over HTTPS with the owner's `vulcan` token
from the Keychain item `forgejo` (account `vulcan`), read inside the calling process and never printed; never with the
owner's SSH key. Commits are authored under the agent's own legitimate identity (`AGENTS.md`, "Attribution and work
claims"); the pusher is `vulcan`. Agents do not use `sf-secrets` for Forgejo delivery; it remains the reference
implementation for point 3 above.

**Provider sign-in tokens (a narrow exception to rule 5).** An AI tool needs its own provider session to run. The
exception covers only a session or sign-in token issued by that provider's own supported sign-in flow, including a
provider's documented long-lived sign-in token for unattended use. It does not cover API keys billed per use, forge
tokens, Infisical credentials or any other secret. The token belongs to one role: it is stored either in the tool's
native store, readable only by that role's operating-system account, or in that role's own Infisical project, and it
is listed in the inventory with its owner, expiry and rotation. A token delivered as an environment variable is
inherited by the commands the agent runs, so the agent can read it: that is an accepted risk for this one credential
only. The launch wrapper sets it for the agent process alone, the account holds no other role's credential, and it
never appears in logs, arguments, prompts or files other than its store.

## What stays outside Infisical

Provider-managed OAuth sessions, non-exportable keys, the credentials needed to recover Infisical
itself (they must never depend on it), TLS private keys managed by their own issuer, and runner
registrations. Each exception is listed with its reason in the inventory.
