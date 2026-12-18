<!-- Managed by harkers/repo-standards at revision dc663a21. Use .repo-standards.yml overrides instead of editing this header away. -->

## Summary

What changed and why.

Tracking issue: #

## Verification

In a repository with a PR gate (`scripts/delivery/pr-gate.py`) the gate reads the block below and refuses the merge until the levels your change needs (see `docs/process/verification-levels.md` there) are `passed` with evidence, a reference and a UTC time. Set a level to `not_applicable | reason: ...` only with a real reason. A change to authentication, authorisation, sessions or tokens also needs the `security:` line with named checks (`security: passed | checks: authz negative tests; cargo audit | evidence: ... | ref: ... | at: ...`); unit tests do not stand in for it. Keep the block free of other text; it ends at the first blank line.

Verification:
unit_tested: pending
integration_tested: pending
emulator_verified: pending
production_verified: pending
owner_accepted: pending
security: pending
