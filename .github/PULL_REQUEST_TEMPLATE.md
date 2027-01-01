## Summary

<!-- Link the issue (`Closes #123`), summarize your approach, and explain why. -->

## Program

<!-- Check ONE if contributing through a program (one program label per PR — no double-dipping). -->

- [ ] SWoC'27 (`SWoC27`)
- [ ] ECWoC'27 (`woc-2027` — approved PRs merge starting Jan 16)
- [ ] Independent / Not part of a program

## Verification

<!-- Explain what you ran and any limitations; report any skipped or unrelated failures honestly. Docs-only PRs may mark code/test checks N/A and verify Markdown formatting and links instead. -->

- [ ] I commented on the linked issue and was assigned before opening this PR
- [ ] `make typecheck` passes (`apps/web` + `sdks/typescript`)
- [ ] `make lint` passes (`ruff check` across all Python trees)
- [ ] `make deadcode` passes (`knip` + `vulture`)
- [ ] `make test` passes (all 5 suites)
- [ ] Changes are focused on one problem (no unrelated formatting or dependency upgrades)
- [ ] If touching `apps/web/`, verified in a real browser (screenshots attached if helpful, alongside behavioral explanation)
