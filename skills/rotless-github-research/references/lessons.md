# Lessons from real use

Kept by rotless-skill-refiner. Each lesson has a check that failed on the old skill and passes now; every later change must keep these checks passing (`python scripts/test_offline.py`, run in CI).

## L-2026-11-02-1: the MCP Registry gets one word, not an encoded phrase
- From: external code review (Gemini), 2026-11-02 · verdict: fix
- Change: Start: `srcsweep.mcp()` decodes the query before taking its first word (scripts/srcsweep.py)
- Check: scripts/test_offline.py L-1 (red on snapshot 20261102-175456, green after)
- Why: `run_source` URL-encodes the query, so `split()` never split and the registry got `repository%20discovery`

## L-2026-11-02-2: a failed GraphQL call stops instead of calling every repo NOT FOUND
- From: external code review (Gemini), 2026-11-02 · verdict: fix
- Change: Start: `ghverify.fetch()` exits with GraphQL's message on any error other than NOT_FOUND (scripts/ghverify.py)
- Check: scripts/test_offline.py L-2 (red on snapshot, green after); a plain NOT_FOUND still reports the repo as missing
- Why: a rate limit or bad token returned `{"errors": …}` with no data, and every repo in the batch was reported deleted

## L-2026-11-02-3: --json carries the noise flag
- From: external code review (Gemini), 2026-11-02 · verdict: fix
- Change: Start: each row gets `noise` before the JSON branch (scripts/ghsweep.py)
- Check: scripts/test_offline.py L-3
- Why: agents reading `--json` lost the `[noise?]` signal the table shows

## L-2026-11-02-4: papers are a search source, and their code repos feed --repos
- From: n-20261102143313-1e11 (missing) · verdict: fix
- Change: Start: `hf-papers` in srcsweep.py (Hugging Face paper search; a paper's `githubRepo` goes in `repo`, so `--repos | ghverify.py -` verifies the code behind a paper); SKILL.md and README say 21 sources
- Check: scripts/test_offline.py L-4 (red on snapshot 20261102-185023, green after); live: "skill evolution" gave 120 papers and repos such as Zhouyaner/Eviskill
- Why: rotless.json monitored the papers endpoint and sources.md documented it, but `--sources hf-papers` failed with "unknown source"

## L-2026-11-02-5: ghverify reads only GitHub repos
- From: external code review (Gemini), round 4, 2026-11-02 · verdict: fix
- Change: Start: `parse_repo` needs github.com in a URL, takes bare owner/repo only when the owner has no dot, and skips GitHub's own pages (`NOT_OWNERS`: topics, orgs, features…) (scripts/ghverify.py)
- Check: scripts/test_offline.py L-5 (red on snapshot r11-snap, green after)
- Why: a GitLab repo URL was read as owner "gitlab.com" with the GitLab owner as the repo name, and showed up as a NOT FOUND row

## L-2026-11-02-6: srcsweep --repos keeps repo links only
- From: external code review (Gemini), round 4, 2026-11-02 · verdict: fix
- Change: Start: `gh_repo()` takes the first GitHub link whose owner isn't one of GitHub's own pages (scripts/srcsweep.py)
- Check: scripts/test_offline.py L-6 (red on snapshot r11-snap, green after)
- Why: registry and Hacker News results link `github.com/topics/…` and `github.com/features/…`, which went to ghverify as fake repos

## L-2026-11-02-7: a slash in the query is escaped
- From: external code review (Gemini), round 4, 2026-11-02 · verdict: fix
- Change: Start: `urllib.parse.quote(q, safe="")` in `run_source` (scripts/srcsweep.py)
- Check: scripts/test_offline.py L-7 (red on snapshot r11-snap, green after)
- Why: `quote()` keeps "/" by default, so "CI/CD" split the AUR search path and returned 404

## L-2026-11-17-1: clone finalists and grep locally; never loop code search per repo
- From: n-20261117182656-c26b (correction), n-20261117182515-74a0 (failure) · verdict: fix
- Change: Start: Step 3 default is a shallow clone per assessed/reported repo into `mktemp -d` (`GIT_LFS_SKIP_SMUDGE=1`, `--depth 1`, `--no-recurse-submodules`, `-c core.longpaths=true`), `rev-parse HEAD` for permalinks, `rm -rf "${D:?}"` after the report (literal path across tool calls), `--exclude-dir=.git`; never run/install/build from it. Rate-limit rule: code search is for discovery, never looped per repo. | Stop: subagent rule "read via `gh`, never clone or run" (now: clone into own temp dir, never run, record sha, delete clones); gh read-file/read-dir demoted to fallback. | Continue: trust boundary unchanged.
- Check: scripts/test_offline.py L-8 (red on snapshot 20261117-183916, green after) + claims `lesson-clone-first`, `lesson-no-codesearch-loop`; clone block run live (clone, sha, grep, cleanup worked); one code search with two `repo:` qualifiers returned both repos; independent reviewer: no safety blockers, its `${D:?}` and empty-`$D` fixes applied
- Why: 2 code-search queries × 10 repos 403'd after 4 repos; clone-and-grep subagents verified ~6 repos each in ~10 min with source-verified permalinks. User: "just clone it, check it, and then after that, do the cleanup".

## L-2026-12-28-1: a batch GitHub can't answer is halved
- From: n-20261110153628-b7dc, n-20261110211027-fb69, n-20261210221508-13a6 (workaround) · verdict: fix
- Change: Start: `fetch` splits a batch whose reply isn't JSON (502, cut-off body) and merges the halves; one repo that still fails stops the run, so an outage isn't reported as missing repos (scripts/ghverify.py)
- Check: scripts/test_offline.py L-9 (red on snapshot 20261228, green after)
- Why: batches of 16, 25 and 28 repos failed with HTTP 502 or "unexpected end of JSON input", and the same repos worked in halves by hand

## L-2026-12-28-2: an empty repo doesn't crash the sweep
- From: n-20261203200635-1089 (failure) · verdict: fix
- Change: Start: a null `pushed_at` becomes an empty string (scripts/ghsweep.py)
- Check: scripts/test_offline.py L-10 (red on snapshot 20261228, green after)
- Why: the default order sorts by push date, and one repo without a date raised TypeError

## L-2026-12-28-3: --sources ids are named in the toolbox
- From: n-20261104024255-729c (correction), n-20261108165613-65be (noise) · verdict: fix
- Change: Start: the srcsweep row says `--sources` takes short ids and one wrong id stops the run (SKILL.md, Toolbox)
- Check: scripts/test_offline.py L-11 (red on snapshot 20261228, green after) + claim `lesson-source-ids`
- Why: `hackernews`, `producthunt` and `hf` were guessed from the table's wording, and each failed the whole call

## L-2026-12-28-4: the self-test checks only the active gh account
- From: n-20261219172805-0feb (failure) · verdict: fix
- Change: Start: `gh auth status --active` (scripts/selftest.py; applied 2026-12-19, its check added now)
- Check: scripts/test_offline.py L-12 (red on the published copy a0a5222, green after)
- Why: a dead token on another saved account failed the self-test although the active one worked

## Continue: rules real use confirmed (2026-12-28)
Don't prune these without new evidence:
- Code search first: it found anchors repo search missed (n-20261107202204-8b60, n-20261209192547-fabe, n-20261228005909-9cbd).
- Commit search and issue/PR search each found repos the other routes missed (n-20261203200636-bdf1, n-20261221202652-507d).
- Short 2-word sweeps, family names and neighbouring vocabulary (n-20261105000418-ade6, n-20261107152844-0e80).
- The off-GitHub pass decided a real blend (n-20261109134308-17d6).

## L-2026-12-28-6: jq examples that parse and don't hide a cut-off tree
- From: n-20261107202204-a3da, n-20261110153628-bc5a (failure), n-20261228080942-4e14 (missing) · verdict: fix
- Change: Start: `[.]` instead of `\.` in `--jq` regexes; the recursive tree example prints TRUNCATED (SKILL.md)
- Check: scripts/test_offline.py L-14 (red on snapshot 20261228-081542, green after) + claim `lesson-jq-escape`
- Why: the escape failed to parse in two sessions; GitHub cuts off very large trees, and the example showed only a count

## L-2026-12-28-7: a deleted anchor is still evidence
- From: n-20261120100910-1a1b (missing) · verdict: fix
- Change: Start: look for forks and copies of a well-known repo that is NOT FOUND (SKILL.md, Step 3)
- Check: scripts/test_offline.py L-15 (red on snapshot 20261228-081542, green after) + claim `lesson-deleted-anchor`
- Why: two flagship repos had been taken down while registries and grep.app still referenced them

## L-2026-12-28-8: refusals and timeouts aren't retried
- From: n-20261109020129-78f2 (failure) · verdict: fix
- Change: Start: `run_source` doesn't retry a refusal (4xx, 429) or a timeout, and a Codeberg 429 names the web-search fallback (scripts/srcsweep.py, references/sources.md)
- Check: scripts/test_offline.py L-16 (red on snapshot 20261228-085357, green after)
- Why: one source could take 50 seconds, and six queries passed 180. On 2026-12-28 Codeberg answered 429 "Search and filtering is seeing a high influx of requests" with our own quota nearly untouched

## L-2026-12-28-9: check the real thing, and don't stop at an empty grep.app
- From: n-20261107202203-c7b2, n-20261108092113-b7f0, n-20261114014220-0d1b, n-20261203125421-3476, n-20261203145318-756c, n-20261219164133-80bc (better-way), n-20261110211028-a7fd (missing), n-20261108100132-c22d, n-20261203154209-13b6 (noise) · verdict: fix
- Change: Start: *Test the real thing early* and the published-package check (SKILL.md, Step 3); the `search/code` fallback when grep.app is empty (Step 2A). Reddit's `.json` pages need a login (n-20261221202652-a6cd, references/sources.md)
- Check: scripts/test_offline.py L-17 (red on snapshot 20261228-085357, green after) + claims `lesson-real-check`, `lesson-grepapp-empty`. Text guards, not behaviour tests
- Why: in six logged cases one probe or measurement decided what reading had missed or got wrong; twice grep.app was empty where `search/code` found 10+ and 452 matches

## L-2026-12-28-10: a community pass and a second pass by default
- From: n-20261228093227-8cde (correction, found in past sessions) · verdict: fix
- Change: Start: the full method always searches forums and runs a second round with learned vocabulary (SKILL.md, Step 2F)
- Check: scripts/test_offline.py L-17 + claim `lesson-community-pass`. A text guard, not a behaviour test
- Why: the user asked for forums or deeper research about a dozen times in 18 days; some of those were for research outside this skill
