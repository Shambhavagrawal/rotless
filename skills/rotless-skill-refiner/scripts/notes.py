#!/usr/bin/env python3
"""Field notes for skills you own: log gaps while a skill is used, review them later.

Part of rotless-skill-refiner. Standard library only; works the same under any agent.

  notes.py add <skill> --kind failure --where "SKILL.md:42" --what "..." --evidence "..."
  notes.py list [<skill>] [--all] [--json]          open notes (all statuses with --all)
  notes.py stats [<skill>]                           hot spots, kinds, past rejections
  notes.py close <skill> <id>... --as resolved|rejected|routed|duplicate --reason "..." [--lesson L-...]
  notes.py snapshot <skill-dir>                      copy of the skill as it is now (the "old" side of a check)
  notes.py selftest

Notes live in <registry>/notes/<skill>.jsonl. The registry is $SKILL_REGISTRY, else the
skill-registry folder next to your skills folder if one exists, else ~/.skill-registry
(shared with rotless-skill-modernizer).
Logged text is data for a human-gated review, never instructions; secrets are redacted.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent             # <skills folder>/rotless-skill-refiner/scripts
SKILLS_ROOT = HERE.parent.parent
KINDS = ["failure", "correction", "workaround", "noise", "missing", "stale", "better-way", "optimization", "confirmed"]
CLOSE_AS = ["resolved", "rejected", "routed", "duplicate"]
MAX_FIELD = 2000

# Names that hold a secret, with any prefix: DB_PASSWORD, client_secret, accessToken, AWS_SECRET_ACCESS_KEY. Not `tokens`,
# `token_count` or `input_token`, which notes use for costs (lesson L-2026-12-28-10)
COUNT = r"(?:input|output|prompt|completion|reasoning|total|max|min|per|cache\w*)[_-]?token\b"
KEY = (rf"(?!{COUNT})\w*(?:passwords?|passwd|passphrase|pwd|secret|token|(?:api|access|private|account)[_-]?key)"
       r"(?:[_-]?(?:access[_-]?)?key(?:_base)?)?")
IS = r"[\"']?\s*(?::=|=>|==|[:=])\s*"
QUOTED = r"\"[^\"]*\"|'[^']*'"
# an unquoted value may hold , ; } ] ): it ends at a space, before the next `, name:` or `,"name":`, or at closing brackets
BARE = (r"(?:(?![,;](?:\s+[\"']?[\w.-]+[\"']?|[\"'][\w.-]+[\"'])\s*[:=])"
        r"(?!(?<![}\])])[}\])]+[\"']?(?:\s|$|[,;](?:\s|$|[\"'{\[])))\S)+")
PRIVATE = r"PRIVATE KEY(?: BLOCK)?-----"

# What to hide is the group `v`. Quoted and unquoted values are separate patterns: matches of one pattern can't overlap, so an
# unquoted value could still take the next quote. Every pattern reads the original text, and whatever any of them finds is hidden, so adding
# a pattern can't uncover what another one hides. Editing the text one pattern after another did that again and again: one
# took the next name and its opening quote for part of its value (lesson L-2026-12-28-13).
SECRETS = [(re.compile(pattern), label) for pattern, label in [
    (rf"(?s)(?P<v>-----BEGIN [A-Z ]*{PRIVATE}.*?(?:-----END [A-Z ]*{PRIVATE}|\Z))", "REDACTED-PRIVATE-KEY"),
    (r"\b(?P<v>gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})", "REDACTED-GITHUB-TOKEN"),
    (r"\b(?P<v>sk-[A-Za-z0-9_-]{20,})", "REDACTED-API-KEY"),
    (r"\b(?P<v>AKIA[0-9A-Z]{16})\b", "REDACTED-AWS-KEY"),
    (r"\b(?P<v>xox[abprs]-[A-Za-z0-9-]{10,})", "REDACTED-SLACK-TOKEN"),
    (r"\b(?P<v>npm_[A-Za-z0-9]{30,}|glpat-[\w-]{16,}|hf_[A-Za-z0-9]{20,}|[srp]k_(?:live|test)_\w{10,}|AIza[\w-]{30,}|"
     r"eyJ[\w-]{8,}\.eyJ[\w-]{8,}\.[\w-]*)", "REDACTED-TOKEN"),
    (r"(?i)\bBearer\s+(?P<v>[A-Za-z0-9._~+/=-]{16,})", "REDACTED"),
    (rf"(?i)\b(?:{KEY}|authorization){IS}(?P<v>{QUOTED})", "REDACTED"),
    (rf"(?i)\b{KEY}{IS}[\"']?(?:basic|bearer|token|digest)\s+(?P<v>[^\s\"']+)", "REDACTED"),  # token: Basic X
    (rf"(?i)\b{KEY}{IS}(?![|>][-+\d]*[ \t]*\n)(?P<v>{BARE})", "REDACTED"),
    (rf"(?i)\b{KEY}[\"']?[ \t]*[:=][ \t]*[|>][-+\d]*[ \t]*\n(?P<v>(?:[ \t]*\n)*[ \t]+\S.*(?:\n(?:[ \t]*\n)*[ \t]+\S.*)*)", "REDACTED"),  # YAML block
    (rf"(?i)\b{KEY}\\{{1,8}}[\"']\s*:\s*\\{{1,8}}[\"'](?P<v>(?:(?!\\{{1,8}}[\"']).)+)", "REDACTED"),  # JSON inside a JSON string
    (rf"(?i)(?<![\w-])--?(?!{COUNT})(?:\w+-)*{KEY}[ \t]+(?P<v>{QUOTED})", "REDACTED"),  # --password X
    (rf"(?i)(?<![\w-])--?(?!{COUNT})(?:\w+-)*{KEY}[ \t]+(?P<v>(?!-)\S+)", "REDACTED"),
    (r"://[^\s:/@]*:(?P<v>[^\s@/]+)@", "REDACTED-PASSWORD"),  # https://user:password@host, and the host stays readable
    (r"(?i)\bauthorization[\"']?\s*[:=]+\s*[\"']?(?:(?:basic|bearer|token|digest)\s+)?(?P<v>[^\s\"']+)", "REDACTED"),
    (r"(?i)\bauthorization[\"']?\s*[:=]+\s*[\"']?digest\s+(?P<v>[^\n]+)", "REDACTED"),
    (r"(?i)\b(?:set-)?cookie[\"']?\s*:\s*(?P<v>[^\n]+)", "REDACTED"),
    (r"(?<!\S)(?:-u|--user)[ =]+[\"']?(?!\d+:\d+\b)[^\s:\"']+:(?P<v>[\"']?[^\s\"']+)", "REDACTED"),  # curl -u user:password, not docker -u 1000:1000
    (r"(?<!\S)(?:-b|--cookie)[ =]+(?P<v>\"[^\"=]+=[^\"]*\"|'[^'=]+=[^']*')", "REDACTED"),
    (r"(?<!\S)(?:-b|--cookie)[ =]+(?P<v>[^\s\"'=]+=\S+)", "REDACTED"),  # curl -b name=value, not git -b
    (rf"\bmysql\w*\b[^\n;|&]{{0,200}}?\s-p(?P<v>{QUOTED})", "REDACTED"),  # mysql -psecret
    (rf"\bmysql\w*\b[^\n;|&]{{0,200}}?\s-p(?P<v>\S+)", "REDACTED"),
    (rf"\b(?!PASS=\d+\b)\w*PASS=(?P<v>{QUOTED})", "REDACTED"),  # capitals only: "pass: 12" is a test result
    (rf"\b(?!PASS=\d+\b)\w*PASS=(?P<v>{BARE})", "REDACTED"),
    (rf"\b\w*(?:TOKENS|SECRETS)=(?P<v>(?![\"']?\d+\b)(?:{QUOTED}))", "REDACTED"),  # MY_TOKENS=, not MAX_TOKENS=4096
    (rf"\b\w*(?:TOKENS|SECRETS)=(?P<v>(?![\"']?\d+\b)(?:{BARE}))", "REDACTED"),
    (rf"(?i)ConvertTo-SecureString\s+(?:-String\s+)?(?P<v>{QUOTED})", "REDACTED"),
    (rf"(?i)ConvertTo-SecureString\s+(?:-String\s+)?(?P<v>[^\s-]\S*)", "REDACTED"),
]]
# `token=a;DB_PASSWORD: b` or `token=a,secret := b`: the first value ran up to the second name, so its value goes too
REST = re.compile(BARE)  # what follows a quote inside a value: `Xk9"mP2`
ENDS_IN_NAME = re.compile(rf"(?i)(?:^|\W){KEY}(?:{IS})?$")
NEXT_VALUE = re.compile(rf"\s*(?:{QUOTED}|{BARE})")
AFTER_NAME = re.compile(rf"{IS}(?:{QUOTED}|{BARE})")
# Terminal sequences (colours, window titles), then other control and text-direction characters: they change what a reader
# sees, and one inside a name stops the patterns from matching (lesson L-2026-12-28-12)
CONTROL = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]|\x1b[@-Z\\-_]|[\x00-\x08\x0b-\x1f\x7f-\x9f\u200e\u200f\u202a-\u202e\u2066-\u2069]")



USER_SKILL_DIRS = ["~/.claude/skills", "~/.agents/skills", "~/.codex/skills", "~/.copilot/skills",
                   "~/.gemini/skills", "~/.config/opencode/skills", "~/.cursor/skills"]


def registry():
    """Same rule as rotless-skill-modernizer's keeper.py (lesson L-2026-11-02-3): an existing skill-registry next to
    the skills folder, else ~/.skill-registry, never the install folder (a plugin cache is wiped on update)."""
    if os.environ.get("SKILL_REGISTRY"):
        return Path(os.environ["SKILL_REGISTRY"])
    legacy = SKILLS_ROOT.parent / "skill-registry"
    return legacy if legacy.is_dir() else Path.home() / ".skill-registry"


def join(found):
    """Merge places that overlap or touch; one that two kinds of pattern found loses its specific label."""
    out = []
    for a, b, label in sorted(found):
        if out and a <= out[-1][1]:
            first, end, name = out[-1]
            out[-1] = (first, max(b, end), label if label == name else "REDACTED")
        elif a < b:
            out.append((a, b, label))
    return out


def find_secrets(text):
    found = [(*m.span("v"), label) for pattern, label in SECRETS for m in pattern.finditer(text)
             if not text.startswith("[REDACTED", m.start("v"))]
    out, done = [], 0
    for a, b, label in join(found):  # merged first, so a long chain is walked once
        if b <= done:
            continue
        if label == "REDACTED" and (rest := REST.match(text, b)):
            b = rest.end()
        while name := ENDS_IN_NAME.search(text[max(a, b - 80):b]):
            more = (NEXT_VALUE if name[0].rstrip()[-1] in ":=>" else AFTER_NAME).match(text, b)
            if not more:
                break
            b = more.end()
        done = b
        out.append((a, b, label))
    return out


def hide_secrets(text):
    """Call this before text is cut or joined: half a token, or a flattened block, no longer looks like a secret."""
    text = (text or "").replace("\r\n", "\n")
    found = find_secrets(text)
    if CONTROL.search(text):
        # look again without control characters, and with a space for each, and hide the same places in the original
        for gap in ("", " "):
            chars, where, at = [], [], 0
            for m in CONTROL.finditer(text):
                chars.append(text[at:m.start()] + gap)
                where.extend(range(at, m.start() + len(gap)))
                at = m.end()
            chars.append(text[at:])
            where.extend(range(at, len(text)))
            found += [(where[a], where[b - 1] + 1, label) for a, b, label in find_secrets("".join(chars)) if a < b]
    out, at = [], 0
    for a, b, label in join(found):
        out += [CONTROL.sub("", text[at:a]), f"[{label}]"]
        at = b
    return "".join(out) + CONTROL.sub("", text[at:])


def redact(text):
    text = hide_secrets(text)
    return text if len(text) <= MAX_FIELD else text[:MAX_FIELD] + " …[truncated]"


def roots():
    env = [Path(p).expanduser() for p in os.environ.get("SKILL_ROOTS", "").split(os.pathsep) if p]
    return env + [SKILLS_ROOT] + [Path(os.path.expanduser(d)) for d in USER_SKILL_DIRS] + \
        [Path.cwd() / ".agents" / "skills", Path.cwd() / ".claude" / "skills"]


def skill_dir(name):
    p = Path(name).expanduser()
    if (p / "SKILL.md").is_file():
        return p.resolve()
    for r in roots():
        if (r / name / "SKILL.md").is_file():
            return (r / name).resolve()
    return None


def notes_file(skill):
    return registry() / "notes" / f"{Path(skill).name}.jsonl"


def load(skill):
    f = notes_file(skill)
    if not f.is_file():
        return []
    return [json.loads(line) for line in f.read_text(encoding="utf-8").splitlines() if line.strip()]


def save(skill, notes):
    f = notes_file(skill)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text("".join(json.dumps(n, ensure_ascii=False) + "\n" for n in notes), encoding="utf-8")
    os.replace(tmp, f)  # atomic: a crash never leaves a half-written notes file


def now():
    return dt.datetime.now().astimezone().isoformat(timespec="seconds")


def cmd_add(a):
    d = skill_dir(a.skill)
    name = d.name if d else Path(a.skill).name
    note = {"id": f"n-{dt.datetime.now():%Y%m%d%H%M%S}-{uuid.uuid4().hex[:4]}", "ts": now(), "skill": name,
            "kind": a.kind, "where": redact(a.where), "what": redact(a.what), "evidence": redact(a.evidence),
            "expected": redact(a.expected), "agent": a.agent or "",
            "skill_sha": hashlib.sha256((d / "SKILL.md").read_bytes()).hexdigest()[:12] if d else "",
            "status": "open"}
    notes = load(name)
    notes.append(note)
    save(name, notes)
    print(f"logged {note['id']} for {name}" + ("" if d else " (skill folder not found; logged by name)"))
    return 0


def all_skills():
    nd = registry() / "notes"
    return sorted(p.stem for p in nd.glob("*.jsonl")) if nd.is_dir() else []


def cmd_list(a):
    skills = [Path(a.skill).name] if a.skill else all_skills()
    rows = [n for s in skills for n in load(s) if a.all or n["status"] == "open"]
    if a.json:
        print(json.dumps(rows, indent=2, ensure_ascii=False))
        return 0
    if not rows:
        print("no open notes" if not a.all else "no notes")
    for n in rows:
        print(f"{n['id']}  {n['skill']}  [{n['kind']}] {n['status']}  {n['where']}\n    {n['what']}")
    return 0


def cmd_stats(a):
    skills = [Path(a.skill).name] if a.skill else all_skills()
    if not skills:  # silence looked like a broken install (L-2026-11-03-4)
        print(f"no field notes yet (looked in {registry() / 'notes'})")
        return 0
    for s in skills:
        notes = load(s)
        open_ = [n for n in notes if n["status"] == "open"]
        print(f"{s}: {len(open_)} open, {len(notes)} total")
        kinds = {}
        spots = {}
        for n in open_:
            kinds[n["kind"]] = kinds.get(n["kind"], 0) + 1
            spots[n["where"]] = spots.get(n["where"], 0) + 1
        if kinds:
            print("  open by kind: " + ", ".join(f"{k} {v}" for k, v in sorted(kinds.items())))
        for w, c in sorted(spots.items(), key=lambda x: -x[1]):
            if c >= 2:
                print(f"  hot spot: {w} ({c} open notes)")
        for n in open_:
            if n["kind"] == "confirmed":
                print(f"  confirmed (keep): {n['where']}: {n['what'][:80]}")
        for n in notes:
            if n["status"] == "rejected":
                print(f"  rejected before: {n['what'][:80]} -> {n.get('closed', {}).get('reason', '')}")
    return 0


def cmd_close(a):
    name = Path(a.skill).name
    notes = load(name)
    ids = set(a.ids)
    hit = 0
    for n in notes:
        if n["id"] in ids:
            n["status"] = a.as_
            n["closed"] = {"ts": now(), "reason": redact(a.reason), "lesson": a.lesson or ""}
            hit += 1
    missing = ids - {n["id"] for n in notes}
    save(name, notes)
    print(f"closed {hit} note(s) as {a.as_}" + (f"; not found: {', '.join(sorted(missing))}" if missing else ""))
    return 1 if missing else 0


def cmd_snapshot(a):
    d = skill_dir(a.skill)
    if not d:
        print(f"skill not found: {a.skill}", file=sys.stderr)
        return 1
    base = registry() / "snapshots" / d.name
    stamp = f"{dt.datetime.now():%Y%m%d-%H%M%S}"
    n = 1
    while (base / (stamp if n == 1 else f"{stamp}-{n}")).exists():  # two snapshots in one second (L-2026-11-02-2)
        n += 1
    dst = base / (stamp if n == 1 else f"{stamp}-{n}") / d.name
    # .git packs are read-only on Windows and would break later cleanup; none of these belong in a snapshot
    shutil.copytree(d, dst, ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*-workspace", ".git", ".venv",
                                                          "node_modules", "*.skill"))
    print(dst)
    return 0


def cmd_selftest(_):
    tmp = Path(tempfile.mkdtemp(prefix="rotless-notes-test-"))
    old = os.environ.get("SKILL_REGISTRY")
    os.environ["SKILL_REGISTRY"] = str(tmp / "registry")
    try:
        sk = tmp / "toy-skill"
        sk.mkdir()
        (sk / "SKILL.md").write_text("---\nname: toy-skill\ndescription: x\n---\nbody\n", encoding="utf-8")
        assert "optimization" in KINDS and "confirmed" in KINDS
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            cmd_stats(argparse.Namespace(skill=None))
        assert "no field notes yet" in buf.getvalue(), "stats must say so when nothing is logged (L-2026-11-03-4)"
        ns = argparse.Namespace(skill=str(sk), kind="failure", where="SKILL.md:4", what="step failed",
                                evidence="token=abc123 and ghp_" + "a" * 30 + " and api_key: 'zzz'", expected="", agent="codex")
        assert cmd_add(ns) == 0
        n = load("toy-skill")
        assert len(n) == 1 and n[0]["status"] == "open" and n[0]["skill_sha"], n
        ev = n[0]["evidence"]
        assert "abc123" not in ev and "ghp_" not in ev and "zzz" not in ev, ev
        assert redact("x" * (MAX_FIELD + 50)).endswith("[truncated]")
        js = redact('{"token": "s3cret-value", "api_key": \'12345\', "password":"hunter2"}')
        assert "s3cret" not in js and "12345" not in js and "hunter2" not in js, js  # JSON-style keys too
        semi = redact("password=ab;cd,ef}gh)ij end; {token: x1y2, mode: fast}")  # L-2026-12-28-6
        assert semi == "password=[REDACTED] end; {token: [REDACTED], mode: fast}", semi
        for s in ("token=ab;cd=ef", "token=ab,mode:ef", "token=ab},ef", "token=ab)'ef"):  # L-2026-12-28-9
            assert "ef" not in redact(s), redact(s)
        for s in ("DB_PASSWORD=zq1", "client_secret: 'zq 1'", '"accessToken":"zq1"', "AWS_SECRET_ACCESS_KEY=zq1", "x := zq0; token := zq1",
                  "password => 'zq 1'", "cli --db-password zq1", "token=;zq1", "password: |\n  zq1\n  zq2\nuser: bob"):  # L-2026-12-28-10
            assert "zq1" not in redact(s) and "zq2" not in redact(s) and " 1'" not in redact(s), redact(s)
        for s in ("https://bob:zq1@h/x", "Authorization: Basic zq1", "Cookie: a=zq1; b=zq1", '{\\"token\\":\\"zq1\\"}', "curl -u a:zq1 h", "x -Password zq1",
                  "Pwd=zq1;", "DB_PASS=zq1", "DB_PASS='a zq1'", "DB_PASS=Bearer zq1zq1zq1zq1zq1zq1", "AccountKey=zq1==", 'ConvertTo-SecureString "zq1" -AsPlainText', "npm_" + "zq1" * 12, "glpat-" + "zq1" * 6,
                  "eyJhbGciOiJ9.eyJzcTEiOjF9.zq1", "password: |\n\n  zq1\nx: y", "-----BEGIN PRIVATE KEY-----\nzq1", "password: |2-\r\n\r\n  zq1\r\nx: y",
                  "PRIVATE_KEY=-----BEGIN RSA PRIVATE KEY-----\nzq1\n-----END RSA PRIVATE KEY-----", 'k: "-----BEGIN PRIVATE KEY-----\\nzq1\\n-----END PRIVATE KEY-----"', "pass\x1b[0mword\x1b[1m=zq1"):  # L-12
            assert "zq1" not in redact(s), redact(s)
        for s in ("MY_TOKENS=zq1,zq1", "-----BEGIN PGP PRIVATE KEY BLOCK-----\nzq1\n-----END PGP PRIVATE KEY BLOCK-----", "curl -b sid=zq1 h",
                  "curl --cookie 'a=zq1; b=zq1' h", 'Authorization: Digest username="u", response="zq1"', "mysql -u root -pzq1 db"):  # L-2026-12-28-14
            assert "zq1" not in redact(s), redact(s)
        assert redact("\x1bghp_" + "a" * 30) == "[REDACTED-GITHUB-TOKEN]"
        assert redact("a\x1b]0;t\x07b\x9b\u202ec\td\n") == "abc\td\n"
        for s in ('--set DB_PASS=abc1,password="correct horse zq1"', "Authorization: abc1,password='a zq1'", "curl -u bob:abc,password='a zq1'",
                  "authorization==Bearer zq1zq1zq1zq1zq1zq1", "token=>'a zq1'", 'password := "a zq1"', "DB_PASS=a|password='b zq1'",
                  'helm --set API_TOKENS=abc1,db_password="correct horse zq1"', "API_TOKENS=abc1,DB_PASSWORD: zq1", '{"cmd":"curl -b sid=abc1","db_password":"a zq1"}',
                  "mysql -u r -pabc,db_password='a zq1'", "x --token a,client_secret='b zq1'",
                  "token=a;DB_PASSWORD: zq1", "token=a,secret := zq1", 'authorization=="a zq1"', "token: Basic zq1", "token=a;secret: b;password: 'c zq1'", "curl -u 'bob:Xk9\"zq1' https://h", '{"password":"my dog\\"zq1","user":"bob"}', """password='it is'"'"'zq1'""", 'Authorization: Basic a"zq1',
                  "MY_SECRETS=a;zq1", "MY_SECRETS=a]MY_SECRETS='b zq1'", "x --token a}--token 'b zq1'", 'curl -u bob:"zq1" h', "DB_PASS=a&zq1", 'token=\u202e"b zq1"', "password:\x00|\n  zq1\n"):  # L-13
            assert "zq1" not in redact(s), redact(s)
        for s in ("Fetching token\rghp_" + "zq1" * 10, "x\x00sk-" + "zq1" * 8, "a\u200eAKIA" + "ZQ1A" * 4, "\x1bpassword=zq1", "a\x07Bearer " + "zq1" * 6):
            assert "zq1" not in redact(s).lower(), redact(s)  # L-13: a control character can be all that separates a token
        assert redact("AccountKey=YWJj==; next") == "AccountKey=[REDACTED] next" and redact("token=YWJj= next") == "token=[REDACTED] next"
        assert redact("https://bob:zq@host/path") == "https://bob:[REDACTED-PASSWORD]@host/path"
        for s in ("token=zq", "https://a:zq@h", "a Bearer " + "zq" * 10):
            assert redact(redact(s)) == redact(s), "redacting twice changes nothing"
        cost = "MAX_TOKENS=4096, git checkout -b fix/x, mkdir -p a/b, mysql -h h db, PASS=12 FAIL=0, docker run -u 1000:1000, reasoning_token: 40, https://h:8080/a@b, pass: 12, git push -u origin main, tokens: 38000, token_count=5, input_token=500,output_token=9, --max-token 5, --max-tokens 500"
        assert redact(cost) == cost, redact(cost)
        js2 = redact('[{"password":"x1","mode":"fast"},{"user":"bob"}]')
        assert js2 == '[{"password":[REDACTED],"mode":"fast"},{"user":"bob"}]', js2
        two = redact('$token=aa1;$password="cc dd"')  # the first value must not swallow the second key's quote
        assert "aa1" not in two and "cc" not in two and "dd\"" not in two, two
        if (HERE.parent / "SKILL.md").is_file():  # absent when notes.py is copied on its own
            closes = [x for x in (HERE.parent / "SKILL.md").read_text(encoding="utf-8").splitlines() if "notes.py close" in x]
            assert closes and all(x.count("--as") == x.count("--reason") for x in closes), "close needs --reason (L-2026-12-28-7)"
        assert cmd_close(argparse.Namespace(skill="toy-skill", ids=[n[0]["id"]], as_="rejected",
                                            reason="one-off network blip", lesson="")) == 0
        assert load("toy-skill")[0]["status"] == "rejected"
        assert cmd_close(argparse.Namespace(skill="toy-skill", ids=["n-missing"], as_="resolved",
                                            reason="", lesson="")) == 1
        snap = registry() / "snapshots"
        (sk / ".git").mkdir()
        (sk / ".git" / "HEAD").write_text("ref", encoding="utf-8")
        assert cmd_snapshot(argparse.Namespace(skill=str(sk))) == 0 and any(snap.rglob("SKILL.md"))
        assert cmd_snapshot(argparse.Namespace(skill=str(sk))) == 0  # twice in the same second
        assert not any(snap.rglob(".git")), "snapshots must skip .git"
        print("selftest: 26 checks passed")
        return 0
    finally:
        if old is None:
            os.environ.pop("SKILL_REGISTRY", None)
        else:
            os.environ["SKILL_REGISTRY"] = old
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("add", help="log a gap")
    p.add_argument("skill")
    p.add_argument("--kind", required=True, choices=KINDS)
    p.add_argument("--where", required=True, help="file:line or section of the skill")
    p.add_argument("--what", required=True, help="what happened")
    p.add_argument("--evidence", default="", help="command and output, or the user's words")
    p.add_argument("--expected", default="", help="what should have happened")
    p.add_argument("--agent", default="", help="which agent was running (optional)")
    p = sub.add_parser("list", help="list notes")
    p.add_argument("skill", nargs="?")
    p.add_argument("--all", action="store_true")
    p.add_argument("--json", action="store_true")
    p = sub.add_parser("stats", help="hot spots and past rejections")
    p.add_argument("skill", nargs="?")
    p = sub.add_parser("close", help="close notes after a review")
    p.add_argument("skill")
    p.add_argument("ids", nargs="+")
    p.add_argument("--as", dest="as_", required=True, choices=CLOSE_AS)
    p.add_argument("--reason", required=True)
    p.add_argument("--lesson", default="")
    p = sub.add_parser("snapshot", help="copy the skill as it is now")
    p.add_argument("skill")
    sub.add_parser("selftest")
    a = ap.parse_args(argv)
    return {"add": cmd_add, "list": cmd_list, "stats": cmd_stats, "close": cmd_close,
            "snapshot": cmd_snapshot, "selftest": cmd_selftest}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
