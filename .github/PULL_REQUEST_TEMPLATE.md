## Summary

<!-- Link the issue (`Closes #123`), summarize your approach, and explain why. -->

## Verification

<!-- Explain what you ran and any limitations; report any skipped or unrelated failures honestly. Docs-only PRs may mark code/test checks N/A and verify Markdown formatting and links instead. -->

- [ ] I commented on the linked issue and was assigned before opening this PR
- [ ] `make typecheck` passes (`apps/web` + `sdks/typescript`)
- [ ] `make lint` passes (`ruff check` across all Python trees)
- [ ] `make deadcode` passes (`knip` + `vulture`)
- [ ] `make test` passes (all 5 suites)
- [ ] Changes are focused on one problem (no unrelated formatting or dependency upgrades)
- [ ] If touching `apps/web/`, verified in a real browser (screenshots attached if helpful, alongside behavioral explanation)
