#!/usr/bin/env python3
"""Offline lesson checks for keeper.py (no network: gh calls are faked, subprocess runs stay local).

  python scripts/test_keeper.py [skill-dir]     # default: this skill; pass a snapshot to see it fail
"""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

skill = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent
tmp = Path(tempfile.mkdtemp(prefix="rotless-keeper-test-"))
os.environ["SKILL_REGISTRY"] = str(tmp / "registry")  # never touch the real registry
spec = importlib.util.spec_from_file_location("keeper_under_test", skill / "scripts" / "keeper.py")
keeper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(keeper)
fails = []

# L-2: `python`/`python3` in a check run the interpreter running keeper.py (hosts often have only one
# of the two names on PATH); simulate the worst case, no Python on PATH at all
old_path = os.environ.get("PATH", "")
os.environ["PATH"] = str(tmp)
rc, out, _ = keeper.run(["python3", "-c", "import sys; print(sys.executable)"])
os.environ["PATH"] = old_path
if rc != 0 or Path(out.strip()).resolve() != Path(sys.executable).resolve():
    fails.append(f"L-2: python3 must map to {sys.executable} (rc={rc}, got {out.strip()!r})")

# L-3: {skill} survives backslashes and spaces in the skill's path
sdir = tmp / "a skill dir"
sdir.mkdir()
res = keeper.chk_command({"id": "t", "run": 'python -c "import os,sys; sys.exit(0 if os.path.isdir(sys.argv[1]) else 3)" {skill}'}, sdir)
if res[0]["status"] != "OK":
    fails.append(f"L-3: {{skill}} was mangled: {res[0]['detail']}")

# L-4: a GraphQL call that fails as a whole is a WARN, not "every repo was deleted"; a real NOT_FOUND still FAILs
real_run = keeper.run
keeper.run = lambda cmd, cwd=None, timeout=180: (1, json.dumps({"errors": [{"type": "RATE_LIMITED", "message": "API rate limit exceeded"}]}), "")
out, _ = keeper.chk_repos([{"type": "github-repo", "repo": "octo/repo"}], {})
if any(r["status"] == "FAIL" for r in out):
    fails.append("L-4: a rate-limited GraphQL call reported repos as deleted")
if shutil.which("gh") and keeper.existing_repos(["octo/repo"]) != {"octo/repo"}:
    fails.append("L-4: existing_repos must keep candidates when GraphQL failed, not drop them")
keeper.run = lambda cmd, cwd=None, timeout=180: (1, json.dumps({"data": {"r0": None}, "errors": [{"type": "NOT_FOUND", "message": "x"}]}), "")
out, _ = keeper.chk_repos([{"type": "github-repo", "repo": "octo/gone"}], {})
if not any(r["status"] == "FAIL" for r in out):
    fails.append("L-4: a repo GraphQL reports NOT_FOUND must still FAIL")
keeper.run = real_run

# L-5: a claim quote with backticks matches the skill's text (both sides normalised the same way)
res = keeper.chk_claim({"id": "q", "quote": "Codex (`codex exec`)"}, [("SKILL.md", ["Verified: Codex (`codex exec`)."])], sdir)
if any("no longer in the skill" in r["detail"] for r in res):
    fails.append("L-5: a backticked quote was reported missing")

# L-6: a keeper.json you didn't mark as yours never gets its commands run
root = tmp / "skills"
mod = root / "rotless-skill-modernizer" / "scripts"
mod.mkdir(parents=True)
shutil.copy2(skill / "scripts" / "keeper.py", mod / "keeper.py")
third = root / "third-party"
third.mkdir()
marker = (tmp / "ran.txt").as_posix()
(third / "SKILL.md").write_text("---\nname: third-party\ndescription: x\n---\nbody\n", encoding="utf-8")
(third / "keeper.json").write_text(json.dumps({"skill": "third-party", "deps": [
    {"type": "command", "id": "x", "run": f"python -c \"open('{marker}', 'w').write('ran')\""}]}), encoding="utf-8")
env = {**os.environ, "SKILL_ROOTS": ""}


def k(*args):
    return subprocess.run([sys.executable, str(mod / "keeper.py"), *args], cwd=tmp, env=env,
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)


k("check", "--all")
if Path(marker).exists():
    fails.append("L-6: check --all ran a command from a skill not marked as yours")
else:
    r = k("check", "third-party")
    if Path(marker).exists() or r.returncode == 0:
        fails.append("L-6: check <skill> on a skill not marked as yours must refuse")
    elif k("own", "third-party").returncode != 0 or (k("check", "third-party") and not Path(marker).exists()):
        fails.append("L-6: after `own`, check must run the skill's commands")

# L-7: `lint` is an offline gate: a claim quote missing from the text fails it, a clean skill passes
lint = root / "linty"
lint.mkdir()
(lint / "SKILL.md").write_text("---\nname: linty\ndescription: x\n---\nThe sky is blue.\n", encoding="utf-8")
(lint / "keeper.json").write_text(json.dumps({"skill": "linty", "deps": [], "claims": [{"id": "c", "quote": "the sky is green"}]}), encoding="utf-8")
bad = k("lint", str(lint)).returncode
(lint / "keeper.json").write_text(json.dumps({"skill": "linty", "deps": [], "claims": [{"id": "c", "quote": "the sky is blue"}]}), encoding="utf-8")
good = k("lint", str(lint)).returncode
if bad == 0 or good != 0:
    fails.append(f"L-7: lint must fail on an orphaned claim quote and pass a clean skill (exit {bad}/{good})")

# L-8: a server outage (5xx, 429) is a WARN to rerun, not "the endpoint moved"; a 404 still FAILs
real_http = keeper.http
for code, want in ((503, "WARN"), (429, "WARN"), (404, "FAIL")):
    keeper.http = lambda *a, **k: (code, "")
    got = keeper.chk_http({"id": "h", "url": "https://example.invalid/api"}, None)[0]["status"]
    got_doc = keeper.chk_doc({"id": "d", "url": "https://example.invalid/doc"}, None)[0][0]["status"]
    if got != want or got_doc != want:
        fails.append(f"L-8: HTTP {code} must be {want} (api check gave {got}, doc check gave {got_doc})")
keeper.http = real_http

# L-9: extract() only reads shell commands: not markdown/text templates, tables, diagrams, comments or a|b flag values
ex = tmp / "extract-skill"
ex.mkdir()
fence = "`" * 3
(ex / "SKILL.md").write_text("\n".join([
    "---", "name: extract-skill", "description: x", "---",
    fence + "markdown", "| repo | role | last substantive commit | license |", "|---|---|---|---|", fence,
    fence, "idea ─► research ─► create", "your skill/      keeper.py", fence,
    fence + "bash", "gh search code foo   # relevance filter; homonyms drag in noise",
    "python notes.py add x --kind failure|correction|workaround", fence, ""]), encoding="utf-8")
clis = set(keeper.extract(ex)[0]["cli"])
if clis - {"gh", "python"}:
    fails.append(f"L-9: extract() took non-commands for CLIs: {sorted(clis - {'gh', 'python'})}")

# L-10: coverage() normalises claim quotes like chk_claim, so a backticked quote covers its limit
cov = keeper.coverage({"claims": [{"id": "l", "quote": "`search` 30/min"}]},
                      {"cli": {}, "sub": {}, "url": {}, "repo": {}, "version": {}, "limit": {"search 30/min": "SKILL.md:1"}}, offline=True)
if any(r["id"].startswith("gap:claim") for r in cov):
    fails.append("L-10: a backticked claim quote left its limit reported as untracked")

# L-11: claim and MCP checks treat a server outage as WARN with the status, not CHANGED or a parse error
real_http = keeper.http
keeper.http = lambda *a, **k: (503, '{"error": "unavailable"}')
cl = keeper.chk_claim({"id": "c", "quote": "the sky is blue", "check": {"http": "https://example.invalid", "jsonPath": "n", "equals": 1}},
                      [("SKILL.md", ["the sky is blue"])], tmp)
mc = keeper.chk_mcp({"id": "m", "url": "https://example.invalid/mcp", "expectTools": {"t": []}}, None)
if cl[0]["status"] != "WARN" or "503" not in cl[0]["detail"] or mc[0]["status"] != "WARN" or "503" not in mc[0]["detail"]:
    fails.append(f"L-11: a 503 must be WARN with the status (claim: {cl[0]['status']} {cl[0]['detail'][:60]!r}; mcp: {mc[0]['detail'][:60]!r})")
keeper.http = real_http

# L-12: installed as a plugin (or anywhere else), keeper finds your skills in the standard user folders and keeps
# its state outside the install folder; an existing registry next to the skills folder keeps being used
home = tmp / "home"
mine = home / ".claude" / "skills" / "my-skill"
mine.mkdir(parents=True)
(mine / "SKILL.md").write_text("---\nname: my-skill\ndescription: x\n---\nbody\n", encoding="utf-8")
(mine / "keeper.json").write_text(json.dumps({"skill": "my-skill", "deps": []}), encoding="utf-8")
cache = home / ".claude" / "plugins" / "cache" / "rotless" / "rotless" / "1.0.0" / "skills"
for name, script in (("rotless-skill-modernizer", "keeper.py"), ("rotless-skill-refiner", "notes.py")):
    src = (skill if name == "rotless-skill-modernizer" else skill.parent / name) / "scripts" / script
    if src.is_file():
        (cache / name / "scripts").mkdir(parents=True)
        shutil.copy2(src, cache / name / "scripts" / script)
env12 = {k: v for k, v in os.environ.items() if k not in ("SKILL_REGISTRY", "SKILL_ROOTS")}
env12.update({"HOME": str(home), "USERPROFILE": str(home)})


def where(script_dir, code):
    r = subprocess.run([sys.executable, "-c", f"import sys; sys.path.insert(0, r'{script_dir}'); {code}"],
                       cwd=tmp, env=env12, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60)
    return r.stdout.strip() or r.stderr.strip()[-200:]


kdir = cache / "rotless-skill-modernizer" / "scripts"
reg = where(kdir, "import keeper; print(keeper.REGISTRY)")
found = where(kdir, "import keeper; print(','.join(d.name for d in keeper.manifest_skills()))")
# compare resolved paths: Windows runners spell temp folders with 8.3 short names (RUNNER~1)
if Path(reg).resolve() != (home / ".skill-registry").resolve():
    fails.append(f"L-12: a plugin install must keep state in ~/.skill-registry, not {reg}")
if "my-skill" not in found.split(","):
    fails.append(f"L-12: skills in ~/.claude/skills must be found from a plugin install (found {found!r})")
ndir = cache / "rotless-skill-refiner" / "scripts"
if ndir.is_dir():
    nreg = where(ndir, "import notes; print(notes.registry())")
    if Path(nreg).resolve() != Path(reg).resolve():
        fails.append(f"L-12: notes.py and keeper.py must share one registry ({nreg} vs {reg})")
legacy = home / ".claude" / "skill-registry"
legacy.mkdir()
inst = home / ".claude" / "skills" / "rotless-skill-modernizer" / "scripts"
inst.mkdir(parents=True)
shutil.copy2(skill / "scripts" / "keeper.py", inst / "keeper.py")
if Path(where(inst, "import keeper; print(keeper.REGISTRY)")).resolve() != legacy.resolve():
    fails.append("L-12: an existing skill-registry next to the skills folder must keep being used")

# L-13: the manifest is rotless.json; a skill still carrying keeper.json (the old name) keeps working
newer = root / "new-name"
newer.mkdir()
(newer / "SKILL.md").write_text("---\nname: new-name\ndescription: x\n---\nThe sky is blue.\n", encoding="utf-8")
(newer / "rotless.json").write_text(json.dumps({"skill": "new-name", "deps": []}), encoding="utf-8")
older = root / "old-name"
older.mkdir()
(older / "SKILL.md").write_text("---\nname: old-name\ndescription: x\n---\nThe sky is blue.\n", encoding="utf-8")
(older / "keeper.json").write_text(json.dumps({"skill": "old-name", "deps": []}), encoding="utf-8")
names13 = k("lint", str(newer), str(older))
if names13.returncode != 0 or "new-name: ok" not in names13.stdout or "old-name: ok" not in names13.stdout:
    fails.append(f"L-13: lint must accept rotless.json and the old keeper.json ({names13.stdout.strip()[:200]})")
k("own", "new-name")
k("own", "old-name")
chk13 = k("check", "old-name")
if "rotless.json" not in chk13.stdout + chk13.stderr:
    fails.append("L-13: checking a skill with keeper.json should suggest renaming it to rotless.json")
draft = root / "drafty"
draft.mkdir()
(draft / "SKILL.md").write_text("---\nname: drafty\ndescription: x\n---\nThe sky is blue.\n", encoding="utf-8")
k("init", str(draft))
if not (draft / "rotless.draft.json").is_file():
    fails.append(f"L-13: init must write rotless.draft.json (wrote {sorted(p.name for p in draft.iterdir())})")

# L-14: a new repo in a skill's landscape stays reported until it's reviewed (ack), then stops
fake_research = tmp / "fake-research"
(fake_research / "scripts").mkdir(parents=True)
(fake_research / "scripts" / "ghsweep.py").write_text("", encoding="utf-8")
real_find, real_run14 = keeper.find_skill, keeper.run
keeper.find_skill = lambda name, include_synced=False: (fake_research, 1)
rows = [{"fullName": n, "stars": 5, "description": "x", "matched": ["q"]} for n in ("a/a", "b/b")]
keeper.run = lambda cmd, cwd=None, timeout=180: (0, json.dumps(rows), "")
search = {"name": "space", "queries": ["q"]}
r1, s1 = keeper.chk_search(search, {"seen": ["a/a"]})
r2, s2 = keeper.chk_search(search, s1)
if r2[0]["status"] != "NEW" or "b/b" not in r2[0]["detail"] or r2[0].get("value") != ["b/b"]:
    fails.append(f"L-14: an unreviewed new repo must stay NEW on the next check (got {r2[0]['status']}: {r2[0]['detail'][:60]})")
elif not hasattr(keeper, "accept_search") or keeper.chk_search(search, keeper.accept_search(s2, ["b/b"]))[0][0]["status"] != "OK":
    fails.append("L-14: after review (accept_search), the repo must no longer be reported")
keeper.find_skill, keeper.run = real_find, real_run14

# L-15: freshness. A clean check stamps `checked`, `updated` stamps the update date, and `status` names a skill
# that hasn't been updated or checked within its remindAfterDays (default 15)
fresh = root / "freshy"
fresh.mkdir()
(fresh / "SKILL.md").write_text("---\nname: freshy\ndescription: x\n---\nThe sky is blue.\n", encoding="utf-8")
(fresh / "rotless.json").write_text(json.dumps({"skill": "freshy", "deps": [], "updated": {"date": "2026-01-01", "note": "old"},
                                                "remindAfterDays": 7}), encoding="utf-8")
k("own", "freshy")
before = k("status").stdout
k("check", "freshy")
after_check = json.loads((fresh / "rotless.json").read_text(encoding="utf-8"))
k("updated", "freshy", "--note", "test edit")
after_upd = json.loads((fresh / "rotless.json").read_text(encoding="utf-8"))
after = k("status").stdout
import datetime as _dt
today = _dt.date.today().isoformat()
if "freshy" not in before:
    fails.append(f"L-15: status must name a skill not updated or checked for longer than its remindAfterDays ({before.strip()[:120]})")
if after_check.get("checked") != today:
    fails.append(f"L-15: a clean check must stamp checked={today} in rotless.json (got {after_check.get('checked')})")
if (after_upd.get("updated") or {}).get("date") != today:
    fails.append("L-15: `keeper.py updated` must stamp updated.date")
if "freshy" in after.split("not updated or checked")[-1].split(";")[0] and "not updated or checked" in after:
    fails.append(f"L-15: after a check, the skill must not be reported as stale ({after.strip()[:120]})")

# L-17: a CLI without per-subcommand help sets subHelp false; needs are looked up in its --help, never run
real_run17, which17, ran17 = keeper.run, keeper.shutil.which, []
keeper.shutil.which = lambda name: name
keeper.run = lambda cmd, cwd=None, timeout=180: ran17.append(cmd) or (
    (0, "adb 1.0.41\n devices [-l]   list devices\n shell [-e ESCAPE] [COMMAND...]\n", "") if len(cmd) == 2 else (1, "", "no devices"))
adb = {"type": "cli", "name": "adb", "subHelp": False}
ok17 = keeper.chk_cli({**adb, "needs": ["devices", "shell input keyevent"]}, None, tmp)
gone17 = keeper.chk_cli({**adb, "needs": ["teleport"]}, None, tmp)
if ok17[0]["status"] != "OK" or gone17[0]["status"] != "FAIL" or any("keyevent" in c for c in ran17):
    fails.append(f"L-17: subHelp false must check the tool's own help and run no subcommand ({ok17[0]['detail'][:80]!r}, {gone17[0]['status']})")
keeper.run, keeper.shutil.which = real_run17, which17

# L-18: two doc deps with a long shared URL prefix and no id keep separate fingerprints
twins = root / "twins"
twins.mkdir()
(twins / "SKILL.md").write_text("---\nname: twins\ndescription: x\n---\nbody\n", encoding="utf-8")
base18 = "https://example.invalid/" + "a" * 60
(twins / "rotless.json").write_text(json.dumps({"skill": "twins", "deps": [{"type": "doc", "url": base18 + x} for x in "12"]}), encoding="utf-8")
keeper.http = lambda url, *a, **k: (200, f"page {url[-1]}")
got18 = [r["status"] for r in keeper.check_skill(twins)[1] if r["id"].startswith("doc:")]
if got18 != ["BASELINE", "BASELINE"]:
    fails.append(f"L-18: unchanged pages with a shared URL prefix were reported CHANGED ({got18})")
keeper.http = real_http

# L-19: unread LEARN or NEW items leave a check unfinished: it says so and doesn't stamp `checked`
import argparse as _ap
import contextlib as _cl
import io as _io
unread = root / "unread"
unread.mkdir()
(unread / "SKILL.md").write_text("---\nname: unread\ndescription: x\n---\nbody\n", encoding="utf-8")
(unread / "rotless.json").write_text(json.dumps({"skill": "unread", "deps": []}), encoding="utf-8")
real19 = keeper.check_skill, keeper.resolve_skill, keeper.owned_names
keeper.resolve_skill, keeper.owned_names = lambda s: unread, lambda: {"unread"}
for status, rid in (("LEARN", "x"), ("NEW", "x"), ("WARN", "repos"), ("WARN", "search:x"), ("OK", "x")):
    keeper.check_skill = lambda d: ({"skill": "unread", "deps": []}, [keeper.result(rid, status, "x")])
    with _cl.redirect_stdout(_io.StringIO()) as out19:
        try:
            keeper.cmd_check(_ap.Namespace(all=False, skills=["unread"]))
        except SystemExit:
            pass
    stamped = "checked" in json.loads((unread / "rotless.json").read_text(encoding="utf-8"))
    if stamped != (status == "OK") or ("Not finished" in out19.getvalue()) != (status != "OK"):
        fails.append(f"L-19: with {status} left, checked stamped={stamped}, output {out19.getvalue()[-80:]!r}")
keeper.check_skill, keeper.resolve_skill, keeper.owned_names = real19

# L-20: a request timeout (408) is a WARN to rerun, like 429 and 5xx
keeper.http = lambda *a, **k: (408, "")
got20 = keeper.chk_http({"id": "h", "url": "https://example.invalid/api"}, None)[0]["status"]
if got20 != "WARN":
    fails.append(f"L-20: HTTP 408 must be WARN (got {got20})")
keeper.http = real_http

# L-21: network checks run side by side, and results keep the manifest's order
import time as _time
many = root / "many"
many.mkdir()
(many / "SKILL.md").write_text("---\nname: many\ndescription: x\n---\nbody\n", encoding="utf-8")
(many / "rotless.json").write_text(json.dumps({"skill": "many", "deps": [
    {"type": "http", "id": f"h{i}", "url": f"https://example.invalid/{i}"} for i in range(6)]}), encoding="utf-8")
keeper.http = lambda *a, **k: _time.sleep(0.5) or (200, "{}")
began = _time.time()
order = [r["id"] for r in keeper.check_skill(many)[1] if r["id"].startswith("h")]
if _time.time() - began > 2 or order != [f"h{i}" for i in range(6)]:
    fails.append(f"L-21: six 0.5 s checks must overlap and keep their order ({_time.time() - began:.1f} s, {order})")
keeper.http = real_http

# L-22: a server that trickles its answer is stopped by a total limit, on success and on an error status
import http.server as _hs
import threading as _th


class Drip(_hs.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(500 if self.path == "/err" else 200)
        self.end_headers()
        try:
            for _ in range(200 if self.path != "/ok" else 1):
                self.wfile.write(b"x")
                self.wfile.flush()
                _time.sleep(0.05)
        except OSError:
            pass

    def log_message(self, *a):
        pass


drip = _hs.ThreadingHTTPServer(("127.0.0.1", 0), Drip)
_th.Thread(target=drip.serve_forever, daemon=True).start()
keeper.HTTP_LIMIT, began = 0.5, _time.time()
for path in ("/slow", "/err"):
    try:
        keeper.http(f"http://127.0.0.1:{drip.server_address[1]}{path}")
        fails.append(f"L-22: a trickling {path} answer must be stopped")
    except TimeoutError:
        pass
if keeper.http(f"http://127.0.0.1:{drip.server_address[1]}/ok") != (200, "x") or _time.time() - began > 4:
    fails.append("L-22: a normal answer must still be read whole, and the limit kept")
drip.shutdown()

# L-23: a rotless.json that isn't valid JSON is reported by name; it doesn't stop the other skills or give a traceback
broken = root / "broken"
broken.mkdir()
(broken / "SKILL.md").write_text("---\nname: broken\ndescription: x\n---\nbody\n", encoding="utf-8")
(broken / "rotless.json").write_text('{"skill": "broken",', encoding="utf-8")
k("own", "broken")
for args in (["check", "broken"], ["check", "--all"], ["status"], ["list"], ["ack", "broken", "--note", "x"], ["updated", "broken"]):
    r = k(*args)
    if "Traceback" in r.stderr or "not valid JSON" not in r.stdout + r.stderr:
        fails.append(f"L-23: {args} on a broken rotless.json: {(r.stdout + r.stderr)[-160:]!r}")
for text in (b"[1]", b"\xff\xfe{}", b'{"skill":'):
    (root / "linty" / "rotless.json").write_bytes(text)
    r = k("lint", str(root / "linty"))
    if r.returncode == 0 or "Traceback" in r.stderr:
        fails.append(f"L-23: lint on {text!r}: {(r.stdout + r.stderr)[-160:]!r}")
if (broken / "rotless.json").read_text(encoding="utf-8") != '{"skill": "broken",':
    fails.append("L-23: a broken rotless.json must never be overwritten")

shutil.rmtree(tmp, ignore_errors=True)
if fails:
    print("FAIL\n" + "\n".join(fails))
    sys.exit(1)
print("ok: 21 keeper lessons hold")
