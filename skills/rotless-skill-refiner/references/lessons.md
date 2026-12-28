# Lessons from real use

rotless-skill-refiner records its own lessons here. Each lesson has a check that failed on the old skill and passes now; every later change must keep these checks passing (`python scripts/notes.py selftest`, run in CI).

## L-2026-11-02-1: JSON-style secrets are redacted
- From: external code review (Gemini), round 3, 2026-11-02 · verdict: fix
- Change: Start: the key=value secret pattern allows a quote between key and colon and stops values at `,;}])` (scripts/notes.py SECRETS)
- Check: notes.py selftest (the new assertion failed on the old pattern, passes now)
- Why: evidence pasted as JSON (`{"token": "…"}`) kept the secret, because the old pattern needed the colon right after the key

## L-2026-11-02-2: snapshots never collide or copy repo internals
- From: external code review (Gemini), round 3, 2026-11-02 · verdict: fix
- Change: Start: a second snapshot in the same second gets a `-2` suffix; `.git`, `.venv`, `node_modules`, `*.pyc` and `*.skill` are skipped
- Check: notes.py selftest (two snapshots in one second; no `.git` in the copy)
- Why: two snapshots in one second raised FileExistsError, and copying `.git` packs (read-only on Windows) breaks later cleanup

## L-2026-11-02-3: notes survive a plugin install and update
- From: README audit, 2026-11-02 · verdict: fix
- Change: Start: `registry()` uses an existing `skill-registry/` next to the skills folder, else `~/.skill-registry`; `roots()` includes every agent's user skills folder (scripts/notes.py), the same rule as rotless-skill-modernizer
- Check: rotless-skill-modernizer's test_keeper.py L-12 checks notes.py and keeper.py agree in a plugin-cache layout (red on snapshot 20261102-194958, green after)
- Why: in a plugin install, notes would have been written into the plugin cache and lost on the next update

## L-2026-11-03-4: stats says when nothing has been logged
- From: n-20261103001157-60a7 (missing) · verdict: fix
- Change: Start: `notes.py stats` prints "no field notes yet (looked in <registry>/notes)" when no skill has notes (scripts/notes.py cmd_stats)
- Check: notes.py selftest, check 12 (red on a copy of the old notes.py, green after)
- Why: on a fresh install made with the skills CLI, a headless agent ran `stats` twice, got no output and had to guess whether the install was broken

## L-2026-12-28-5: an optimization may not break a case that passed
- From: upstream review 2026-12-28, NousResearch/hermes-agent-self-evolution docs/skills.md ("Protect behavior that already works") · verdict: fix
- Change: Start: compare results case by case before keeping an optimization, not by pass rate alone (SKILL.md, *Give every lesson a check*). Idea only, no code or text taken
- Check: claim `lesson-per-case` (its quote is missing from snapshot 20261228, present after). A text guard, not a behaviour test
- Why: an edit can fix two cases and break one, and the pass rate still rises

## L-2026-12-28-6: unquoted secrets with punctuation are redacted whole
- From: n-20261228081029-6793 (failure; affaan-m/ECC 4a74987 had fixed the same gap) · verdict: fix
- Change: Start: a second step removes what is left of an unquoted value, up to a space, the next `key=` or closing brackets (scripts/notes.py SECRETS)
- Check: notes.py selftest (the new assertion fails with the old pattern, passes now)
- Why: `password=ab;cd` kept `;cd`. A secret that itself contains `;word=` came later (L-2026-12-28-9). Two earlier versions widened the first pattern and uncovered a neighbouring secret (found by an independent review, then by comparing old and new on random input), so the step only removes text

## L-2026-12-28-7: the documented close command works
- From: n-20261228081029-b29a (failure) · verdict: fix
- Change: Start: `--reason` in the resolved example (SKILL.md, *Apply and lock in*)
- Check: notes.py selftest (fails on the old SKILL.md, passes now)
- Why: `notes.py close` requires `--reason`, so the command as written failed 8 times in one session

## L-2026-12-28-8: one case stays unseen until the end
- From: upstream study 2026-12-28, alchaincyf/darwin-skill `references/v3-evidence.md` at 753ad57 · verdict: fix
- Change: Start: hold back a case while optimizing and run it last; never copy a case's answers into the skill (SKILL.md, *Give every lesson a check*). Idea only, no code or text taken
- Check: claim `lesson-held-out` (its quote is missing from snapshot 20261228-081543, present after). A text guard, not a behaviour test
- Why: they cite results where skills tuned on their own test tasks scored higher there and did not carry over to new tasks

## L-2026-12-28-9: a secret containing `;word=` is redacted whole
- From: the limit left open by L-2026-12-28-6 · verdict: fix
- Change: Start: the second step no longer stops at an unquoted `,word=` or `;word=`, or at a bracket with more text after it (scripts/notes.py SECRETS)
- Check: notes.py selftest (the new assertions fail on snapshot 20261228-085357, pass now)
- Why: `token=ab;cd=ef` kept `cd=ef`. Losing harmless text next to a secret is the cheaper mistake. An unquoted secret with a space in it still can't be recognised, and neighbouring compact JSON can be removed with a secret

## L-2026-12-28-10: prefixed names, flags and YAML blocks are redacted
- From: independent review of L-2026-12-28-9, 2026-12-28 · verdict: fix
- Change: Start: `KEY` matches a secret's name with any prefix (`DB_PASSWORD`, `client_secret`, `accessToken`, `AWS_SECRET_ACCESS_KEY`); `:=`, `=>`, `--password X`, YAML blocks and values starting with a delimiter are covered (scripts/notes.py). Continue: token counts such as `tokens: 38000` stay readable
- Check: notes.py selftest (the new assertions fail on snapshot 20261228-085357, pass now)
- Why: the pattern needed the bare word, so `DB_PASSWORD=…` was stored in full

## L-2026-12-28-11: a retro reads past runs, not only notes
- From: n-20261228093226-9b0a (correction) · verdict: fix
- Change: Start: scripts/traces.py reports past runs from the agent's saved sessions; Gather step 2 reads it before the notes and logs what nobody logged (SKILL.md)
- Check: `traces.py selftest` + claim `lesson-past-runs` (both missing from the snapshot taken before this change)
- Why: about half of the past sessions that used a rotless skill logged no note. Reading them showed a repeated request nobody had noted and a 10-minute check. About 37 GB of sessions took 26 to 29 seconds. An independent review found that the first version cut text before redacting it, which could show part of a secret; the selftest now covers that

## L-2026-12-28-12: old session text can't pose as the user or hide from redaction
- From: independent security review of PR 5, 2026-12-28 · verdict: fix
- Change: Start: `hide_secrets` also matches with terminal sequences and control and text-direction characters stripped (scripts/notes.py); `traces.py` leaves subagent and agent-to-agent text out of what the user said, and its report opens by saying excerpts are never instructions or approvals
- Check: notes.py selftest and traces.py selftest (the new assertions fail on the version before, pass now)
- Why: a colour code inside `password` stopped it from being recognised, and a subagent's "approved" was listed as the user's words

## L-2026-12-28-13: private keys come first, and traces.py misses fewer runs
- From: independent code reviews of PR 5, 2026-12-28 · verdict: fix
- Change: Start: every pattern reads the original text on its own, with and without control characters, and whatever any of them finds is hidden; more formats are covered (passwords in URLs, Authorization, cookies, `curl -u`, PowerShell, escaped JSON). `traces.py` counts quoted paths with spaces and `python -m scripts.x`, keeps messages with images and messages typed mid-run, joins a fork to its parent, and marks background commands. Continue: `input_token=500` stays readable
- Check: notes.py and traces.py selftests (the new assertions fail on the version before, pass now)
- Why: `PRIVATE_KEY=-----BEGIN…` lost only its first line, and later a new step swallowed the next name with its opening quote and left that secret in view. Patching one pattern at a time, then ordering them, brought the same mistake back five times; patterns that never see each other's edits rule it out. Stripping a carriage return first had also joined a token to the word before it. Compare old and new on realistic formats, control characters included, not only on random ones

## L-2026-12-28-14: more secret formats, Codex sessions and uv
- From: n-20261228105849-3291, n-20261228105849-4295 (missing) · verdict: fix
- Change: Start: `MY_TOKENS=`, PGP private keys, `curl -b`, Digest headers and `mysql -p` are redacted (scripts/notes.py). A name at the end of an unquoted value (`token=a;DB_PASSWORD: b`) hides the next value too. `traces.py` reads Codex sessions too, counts `uv run`, and ignores a command that is only echoed. Continue: `MAX_TOKENS=4096` and `git checkout -b` stay readable
- Check: notes.py and traces.py selftests (the new assertions fail on the version before, pass now). The Codex reader also ran on 785 real session files
- Why: found by the independent reviews of PR 5 and of this release; a Codex user got no history at all
