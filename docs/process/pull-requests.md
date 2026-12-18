<!-- Managed by harkers/repo-standards at revision dc663a21. Use .repo-standards.yml overrides instead of editing this header away. -->

# Pull Request Standard

## Where pull requests live

Pull requests are opened, reviewed and merged on Forgejo (`https://forge.harker.systems`, owner
`vulcan`), through its web UI or API. Never open or merge a pull request on the GitHub mirror, and
never use `gh pr`: the next mirror sync wipes it.

## Draft-first lifecycle

Create a draft PR after the first verified implementation commit when practical. Subsequent atomic commits should update the same PR so CI and review can run continuously.

```text
first verified commit
  → push branch
  → create draft PR from repository/default template
  → continue bounded tasks
  → atomic commit + push per validated task
  → independent testing
  → local review
  → conditional cloud/specialist review
  → evidence verification
  → completion packet
  → PR_READY
```

## Required PR content

The managed template is `.forgejo/PULL_REQUEST_TEMPLATE.md`. Forgejo pre-fills it in the web form
only: a pull request opened through the API has to copy the `Verification:` block into its body
itself. A repository that already has its own file at that path keeps it, because sync never
overwrites a file without the managed marker; delete the local file to take the managed one.

A PR records:

- linked issue;
- specification and implementation plan;
- bounded change summary;
- commands/tests and results;
- risk tier;
- review findings and verification disposition;
- evidence references;
- cloud-review boundary where used;
- known risks/limitations;
- completion packet status;
- scope check.

## Readiness gate

A PR may become ready only when:

- configured CI checks pass;
- required independent testing completed;
- required review routes completed;
- material completion/reviewer claims passed evidence verification;
- supported blocking findings are resolved or accepted under explicit repository policy;
- specialist review is complete where triggered;
- completion packet exists;
- scope audit confirms no unrelated changes.

## Merge boundary

`PR_READY` is permission to request/perform final merge according to repository policy; it is not itself a merge instruction. A passing review alone is not merge permission: the merge conditions, roles and exception classes in `delivery-governance.md` decide, and when they are met the coordinator merges without asking again.

## Cloud review

Cloud review receives the minimum necessary evidence. Do not send whole repositories, secrets, credentials, `.env` data, private keys or unrelated source by default.
