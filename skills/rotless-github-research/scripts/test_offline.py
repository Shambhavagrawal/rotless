#!/usr/bin/env python3
"""Offline lesson checks for rotless-github-research's scripts (no network, no gh calls).

  python scripts/test_offline.py [skill-dir]     # default: this skill; pass a snapshot to see it fail
"""
import contextlib
import importlib.util
import io
import json
import re
import sys
from pathlib import Path

skill = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent
scripts = skill / "scripts"
sys.path.insert(0, str(scripts))


def load(name):
    spec = importlib.util.spec_from_file_location(name, scripts / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


fails = []

# L-1: the MCP Registry gets the first word of the query, not the whole URL-encoded phrase
srcsweep = load("srcsweep")
urls = []
srcsweep.get = lambda url, headers=None: urls.append(url) or {"servers": []}
srcsweep.run_source("mcp", "repository discovery", 3)
if not urls or "search=repository&" not in urls[0]:
    fails.append(f"L-1: mcp must search the first word only (asked for {urls[:1]})")

# L-4: hf-papers is a search source; a paper's linked GitHub repo feeds --repos
srcsweep.get = lambda url, headers=None: [{"paper": {"id": "2605.09359", "title": "Skill-R1: Agent Skill Evolution",
                                                    "githubRepo": "https://github.com/octo/skill-r1", "upvotes": 3,
                                                    "publishedAt": "2026-05-10T00:00:00.000Z"}}]
_, res, err = srcsweep.run_source("hf-papers", "skill evolution", 3)
if err or not res or res[1][0]["repo"] != "https://github.com/octo/skill-r1" or not res[1][0]["url"].endswith("/papers/2605.09359"):
    fails.append(f"L-4: hf-papers must search papers and keep the linked repo (err={err}, got={res})")


# L-2: a GraphQL call that fails as a whole (rate limit, bad token) aborts instead of reporting every repo as NOT FOUND
ghverify = load("ghverify")


class Done:
    def __init__(self, out):
        self.stdout, self.stderr, self.returncode = out, "", 1


ghverify.subprocess.run = lambda *a, **k: Done(json.dumps({"errors": [{"type": "RATE_LIMITED", "message": "API rate limit exceeded"}]}))
try:
    got = ghverify.fetch([("octo", "repo")])
    fails.append(f"L-2: fetch returned {got!r} on a failed GraphQL call; it must stop with the error")
except SystemExit as e:
    if "rate limit" not in str(e).lower():
        fails.append(f"L-2: the abort message should carry GraphQL's error (got {e})")
ghverify.subprocess.run = lambda *a, **k: Done(json.dumps({"data": {"r0": None}, "errors": [{"type": "NOT_FOUND", "message": "x"}]}))
try:
    if ghverify.fetch([("octo", "gone")]) != {"r0": None}:
        fails.append("L-2: a plain NOT_FOUND must still come back as a missing repo")
except SystemExit:
    fails.append("L-2: a plain NOT_FOUND must not abort")

# L-3: --json carries the same [noise?] signal as the table
ghsweep = load("ghsweep")
ghsweep.shutil.which = lambda name: "gh"
ghsweep.run_query = lambda q, args: (1, [{"full_name": "someone/awesome-agents", "html_url": "u", "description": "list",
                                          "stargazers_count": 5, "pushed_at": "2026-01-01T00:00:00Z",
                                          "created_at": "2025-01-01T00:00:00Z", "language": None, "topics": [],
                                          "fork": False, "archived": False}])
sys.argv = ["ghsweep.py", "agents", "--json"]
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    ghsweep.main()
rows = json.loads(buf.getvalue())
if not rows or rows[0].get("noise") is not True:
    fails.append(f"L-3: --json rows need a noise flag (got keys {sorted(rows[0]) if rows else []})")

# L-5: ghverify reads only GitHub repos from a URL; other hosts and GitHub's own pages are skipped
want = {"owner/repo": ("owner", "repo"), "https://github.com/o/r.git": ("o", "r"), "git@github.com:o/r.git": ("o", "r"),
        "https://github.com/o/r/blob/main/x.py": ("o", "r"), "https://gitlab.com/owner/repo": None,
        "https://huggingface.co/spaces/foo/bar": None, "gitlab.com/owner/repo": None,
        "https://github.com/topics/mcp": None, "https://github.com/orgs/anthropics": None}
got5 = {s: ghverify.parse_repo(s) for s in want}
if got5 != want:
    fails.append(f"L-5: parse_repo got {[(s, g) for s, g in got5.items() if g != want[s]]}")

# L-6: srcsweep --repos skips GitHub pages that aren't repos (topics, orgs, features…)
gr6 = getattr(srcsweep, "gh_repo", None)
if not gr6 or gr6("see https://github.com/topics/mcp") or gr6("https://github.com/features/copilot") \
        or gr6("https://github.com/anthropics/skills/tree/main") != "anthropics/skills":
    fails.append("L-6: srcsweep.gh_repo must keep owner/repo links and drop topics, orgs and feature pages")

# L-7: a query with a slash is fully escaped, so path-style endpoints (AUR) don't 404
urls = []
srcsweep.get = lambda url, headers=None: urls.append(url) or {"resultcount": 0, "results": []}
srcsweep.run_source("aur", "CI/CD", 3)
if not urls or not urls[0].endswith("/search/CI%2FCD"):
    fails.append(f"L-7: a slash in the query must be escaped (asked for {urls[:1]})")

# L-8: finalists are shallow-cloned and grepped (never run), then deleted; code search isn't looped per repo
md = (skill / "SKILL.md").read_text(encoding="utf-8")
for need in ("GIT_LFS_SKIP_SMUDGE=1 git -c core.longpaths=true clone --depth 1 --no-recurse-submodules",
             "D=$(mktemp -d)", "rev-parse HEAD", 'rm -rf "${D:?}"',"never run, install or build anything from it",
             "never loop code-search queries per repo", "delete your clones when done"):
    if need not in md:
        fails.append(f"L-8: SKILL.md must say {need!r}")
if "read via `gh`, never clone" in md:
    fails.append("L-8: subagent rule still forbids cloning")

# L-9: a batch GitHub can't answer (502, cut-off body) is halved, and every repo keeps its own row
ghverify.subprocess.run = lambda cmd, **k: Done(
    "" if cmd[-1].count("repository(owner") > 2 else
    json.dumps({"data": {f"r{i}": {"n": n} for i, n in enumerate(re.findall(r'name: "(\w+)"', cmd[-1]))}}))
try:
    got9 = ghverify.fetch([("o", f"n{i}") for i in range(5)])
except SystemExit as e:
    got9 = f"exit: {e}"
if got9 != {f"r{i}": {"n": f"n{i}"} for i in range(5)}:
    fails.append(f"L-9: a failed batch must be split and merged in order (got {got9})")
ghverify.subprocess.run = lambda *a, **k: Done("")
try:
    ghverify.fetch([("o", "a"), ("o", "b")])
    fails.append("L-9: a total outage must still stop with an error")
except SystemExit:
    pass

# L-10: an empty repo has no push date; sorting and printing must survive it
repo10 = {"html_url": "u", "description": None, "stargazers_count": 1, "created_at": "2026-01-01T00:00:00Z",
          "fork": False, "archived": False}
ghsweep.run_query = lambda q, args: (2, [{**repo10, "full_name": "a/empty", "pushed_at": None},
                                         {**repo10, "full_name": "a/full", "pushed_at": "2026-01-01T00:00:00Z"}])
sys.argv = ["ghsweep.py", "x", "--sort", "stars"]
try:
    with contextlib.redirect_stdout(io.StringIO()) as out10:
        ghsweep.main()
    if "a/empty" not in out10.getvalue():
        fails.append("L-10: the empty repo must be listed")
except TypeError as e:
    fails.append(f"L-10: a repo without a push date crashed the sweep: {e}")

# L-11: SKILL.md says --sources takes short ids, and the ids it names are real
if "`--sources` takes short ids (`hn`, `mcp`, `hf-models`" not in md or not {"hn", "mcp", "hf-models"} <= set(srcsweep.SOURCES):
    fails.append("L-11: SKILL.md must name real --sources ids")

# L-12: a dead token on another saved gh account must not fail the self-test
if '"auth", "status", "--active"' not in (scripts / "selftest.py").read_text(encoding="utf-8"):
    fails.append("L-12: selftest must check only the active gh account")

# L-13: ghverify reports each repo's license, "none" when GitHub finds none
count = {"totalCount": 0}
repo13 = {"nameWithOwner": "o/r", "url": "u", "description": "", "stargazerCount": 1, "forkCount": 0, "createdAt": "2026-01-01T00:00:00Z",
          "isArchived": False, "isFork": False, "isEmpty": False, "isTemplate": False, "owner": {"__typename": "User"},
          "mentionableUsers": count, "openIssues": count, "closedIssues": count, "mergedPRs": count,
          "releases": {"nodes": []}, "repositoryTopics": {"nodes": []}}
now13 = ghverify.dt.datetime.now(ghverify.dt.timezone.utc)
got13 = [ghverify.analyse("o/r", {**repo13, "licenseInfo": li}, now13).get("license") for li in ({"spdxId": "MIT"}, None)]
if got13 != ["MIT", "none"] or "licenseInfo" not in ghverify.FRAGMENT:
    fails.append(f"L-13: ghverify must report the license (got {got13})")

# L-14: the tree listing says when GitHub cut it off, and the jq escape that fails to parse is named
if "if .truncated then" not in md or "write `[.]`, not" not in md:
    fails.append("L-14: SKILL.md must show the truncated flag and the [.] rule")

# L-15: a deleted anchor is looked up in registries and copies, not dropped
if "it may have been taken down" not in md:
    fails.append("L-15: SKILL.md must say what to do when an anchor is NOT FOUND")

# L-16: a refusal or timeout is reported at once, with Codeberg's fallback; a server error or dropped connection is retried
err16 = srcsweep.urllib.error
for exc, tries in ((err16.HTTPError("u", 429, "x", {}, None), 1), (TimeoutError("slow"), 1), (err16.URLError(TimeoutError(10060, "no answer")), 1), (ConnectionResetError("dropped"), 2), (err16.HTTPError("u", 503, "x", {}, None), 2)):
    calls = []

    def fail(url, headers=None):
        calls.append(url)
        raise exc
    srcsweep.get = fail
    _, _, msg = srcsweep.run_source("codeberg", "x", 1)
    if len(calls) != tries or ("site:codeberg.org" in msg) != ("429" in msg):
        fails.append(f"L-16: {exc!r} must be tried {tries} time(s) and name the fallback (tried {len(calls)}, said {msg!r})")

# L-17: SKILL.md keeps the grep.app fallback, the early real check and the package check
for need in ("run the same terms through `search/code`", "Test the real thing early", "read its published package too"):
    if need not in md:
        fails.append(f"L-17: SKILL.md must say {need!r}")

if fails:
    print("FAIL\n" + "\n".join(fails))
    sys.exit(1)
print("ok: 17 research-script lessons hold")
