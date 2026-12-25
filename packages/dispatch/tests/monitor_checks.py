#!/usr/bin/env python3
"""Checks for the dispatch monitor. test_monitor.py runs the first part as a suite.

Part 1 builds made-up records in a temporary folder and holds the server, the page's own logic
(run in node) and the `aaron-ui` command to them. Part 2 is for your own machine and is not run by
the suite: it recounts the records in a state directory in its own way and compares that with what
the server returns and what the page prints.

    python3 monitor_checks.py                      # part 1
    python3 monitor_checks.py --records            # part 1, then part 2 on the default state directory
    python3 monitor_checks.py --records DIR        # part 2 on another one
"""
import argparse
import collections
import datetime as dt
import glob
import http.client
import json
import os
import re
import socket
import threading
import urllib.request
import subprocess
import sys
import tempfile

PACKAGE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = os.path.join(PACKAGE, "aaron_dispatch", "monitor", "Monitor.dc.html")
LAUNCHER = os.path.join(PACKAGE, "bin", "aaron-ui")
if PACKAGE not in sys.path:
    sys.path.insert(0, PACKAGE)
from aaron_dispatch.monitor import server as monitor  # noqa: E402

# Made-up values shaped like a key and a token, assembled here so that no scanner takes them for real ones.
FAKE_KEY = "sk-" + "abcdefghijklmnopqrstuv"
FAKE_TOKEN = "abcdefgh" + "12345678"
RESULTS = []  # (name, passed, detail) for every check that ran
FAILED = []
QUIET = False


def check(name, ok, detail=""):
    ok = bool(ok)
    RESULTS.append((name, ok, str(detail)))
    if not QUIET:
        print(("ok   " if ok else "FAIL ") + name + (f"  [{detail}]" if detail and not ok else ""))
    if not ok:
        FAILED.append(name)


PAGE_JS = r"""
const fs = require('fs');
const html = fs.readFileSync(process.argv[1], 'utf8');
const js = /data-dc-script[^>]*>([\s\S]*?)<\/script>/.exec(html)[1];
global.window = { DISPATCH: JSON.parse(fs.readFileSync(process.argv[2], 'utf8')), innerWidth: 1440 };
const C = new Function('class DCLogic{constructor(){this.props={}} setState(o){Object.assign(this.state,o)}}\n' + js + '\nreturn Component;')();
const c = new C(), out = {};
for (const range of ['24h', '7d', '30d']) {
  const o = out[range] = {};
  Object.assign(c.state, { view: 'live', range, sel: null, mark: null, open: null });
  let v = c.renderVals(); o.liveRuns = v.p.runs; o.livePct = v.p.pct; o.dots = v.dots.length;
  c.state.view = 'history'; v = c.renderVals(); o.hline = v.hline; o.wallDots = v.days.reduce((a, d) => a + d.runs.length, 0); o.labels = v.days.map((d) => d.label);
  c.state.view = 'flow'; v = c.renderVals(); o.flowLine = v.line; o.outcomes = v.outcomes.map((u) => [u.name, u.v]);
  c.state.view = 'insights'; v = c.renderVals(); o.findings = v.findings.map((f) => [f.text, f.n]);
  o.marks = v.findings.map((f, i) => { Object.assign(c.state, { view: 'insights', mark: null }); c.renderVals().findings[i].show(); const h = c.renderVals(); return h.days.reduce((a, d) => a + d.runs.filter((g) => g.o === 1).length, 0); });
}
console.log(JSON.stringify(out));
"""


def page_numbers(data):
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "data.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        res = subprocess.run(["node", "-e", PAGE_JS, PAGE, path], capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(res.stderr[-800:])
    return json.loads(res.stdout)


def write_run(home, run_id, **meta):
    d = os.path.join(home, "runs", run_id)
    os.makedirs(d)
    meta.setdefault("id", run_id)
    with open(os.path.join(d, "meta.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f)
    return d


ASK_PAGE_JS = r"""
const fs = require('fs');
const html = fs.readFileSync(process.argv[1], 'utf8');
const js = /data-dc-script[^>]*>([\s\S]*?)<\/script>/.exec(html)[1];
const data = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
const make = (D) => { global.window = { DISPATCH: D, innerWidth: 1440 }; const C = new Function('class DCLogic{constructor(){this.props={}} setState(o){Object.assign(this.state,o)}}\n' + js + '\nreturn Component;')(); return new C(); };
const out = {};
let c = make(null); Object.assign(c.state, { view: 'insights', range: '30d' }); out.sample = c.renderVals().canAsk;
c = make(Object.assign({}, data, { ask: false })); Object.assign(c.state, { view: 'insights', range: '30d' }); out.off = c.renderVals().canAsk;
c = make(data); const ids = data.runs.slice(0, 2).map((x) => x.id);
Object.assign(c.state, { view: 'insights', range: '30d', ai: { q: 'Q', range: '30d', status: 'done', text: 'THE ANSWER', runs: ids, unchecked: ['97'] } });
let v = c.renderVals(); out.on = v.canAsk; out.answer = v.answer; out.label = v.aiLabel; out.warn = v.aiWarn; out.show = v.aiShow;
v.aiRuns(); const h = c.renderVals(); out.lit = h.days.reduce((a, d) => a + d.runs.filter((g) => g.o === 1).length, 0); out.who = h.who;
Object.assign(c.state, { view: 'insights', range: '7d', mark: null }); v = c.renderVals(); out.otherRange = v.answer; out.otherShow = v.aiShow;
Object.assign(c.state, { range: '30d', ai: { q: 'Q', range: '30d', status: 'wait' } }); out.wait = c.renderVals().answer;
v = c.renderVals(); v.asks[0].pick(); out.afterPick = c.state.ai;
console.log(JSON.stringify(out));
"""


def ask_page(data):
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "data.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f)
        res = subprocess.run(["node", "-e", ASK_PAGE_JS, PAGE, path], capture_output=True, text=True)
    if res.returncode != 0:
        raise RuntimeError(res.stderr[-800:])
    return json.loads(res.stdout)


def post(port, body, headers):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("POST", "/api/ask", body=body, headers=headers)
    res = conn.getresponse()
    text = res.read().decode("utf-8")
    conn.close()
    return res.status, text


def fetch(port, path):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("GET", path)
    res = conn.getresponse()
    body = res.read()
    conn.close()
    return res.status, dict((k.lower(), v) for k, v in res.getheaders()), body


def secret_shapes():
    """(name, text, the part that must not show) for the ways a secret commonly stands in a brief, a
    log or a config file. Put together from pieces, so that no scanner takes them for real ones."""
    value = "Zq9" + "xY7wV5uT3sR1pN8mK6jH4gF2dC0bA9zX7"
    named = [(name, name + "=" + value) for name in ("password", "DB_" + "PASSWORD", "API_" + "TOKEN", "MY_API_" + "KEY", "AWS_SECRET_ACCESS_" + "KEY", "client_" + "secret", "access_" + "token", "SECRET_" + "KEY", "Account" + "Key")]
    begin, end = "-----BEGIN PRIVATE " + "KEY-----", "-----END PRIVATE " + "KEY-----"
    prefixed = [(p + "…", p + value) for p in ("sk-", "ghp_", "sk_" + "live_", "AIza", "xapp-1-", "xoxb-", "npm_", "hf_", "xai-", "glpat-", "github_" + "pat_")]
    return [(name, text, value[:12]) for name, text in named + prefixed + [
        ("JSON", '{"password": "' + value + '"}'), ("JSON inside JSON", json.dumps(json.dumps({"password": value}))),
        ("a quoted value", 'password = "' + value + '"'), ("a quoted value with spaces", 'password = "two words ' + value + '"'), ("YAML", "api_key: '" + value + "'"),
        ("a Bearer header", "Authorization: Bearer " + value), ("a Basic header", '"Authorization": "Basic ' + value + '"'), ("curl -u", " ".join(["curl", "-u", "admin:" + value, "https://x.test"])),
        ("a URL with a password", "postgres://app:" + value + "@db.test:5432/app"), ("a private key", begin + "\nMIIEvQIBADANBgkqhkiG9w0" + value + "\n" + end),
        ("a private key in a patch, cut off", "+" + begin + "\n+MIIEvQIBADANBgkqhkiG9w0" + value), ("a private key on one line", json.dumps(begin + "\nMIIEvQIBADANBgkqhkiG9w0" + value + "\n" + end)),
    ]] + [("an AWS key id", "AKIA" + "ABCDEFGHIJKLMNOP", "ABCDEFGHIJKLMNOP"), ("a short password", "password=" + "hunter2", "hunter2"),
          ("a JWT", "eyJhbGciOiJIUzI1NiIsInR5cCI6" + "." + "eyJzdWIiOiIxMjM0NTY3ODkwIiwi" + "." + "SflKxwRJSMeKKF2QT4", "eyJzdWIi")]


def redaction_checks(now, alive):
    shapes = secret_shapes()
    leaks = [name for name, text, secret in shapes if secret in monitor.redact("before " + text + " after") or secret in monitor.redact(text)]
    check("redact: every common shape of a secret is hidden", not leaks, str(leaks))
    kept = ["turn finished: 1,204,331 tokens in, 8,120 out", "risk-assessment-for-the-new-billing-export", "http://127.0.0.1:4747/api/runs", "see https://x.test/a:b/c@d", "the token is refreshed hourly",
            "tokens_in=8285560", "--- a/src/password_reset.py", "git@github.com:made/up.git", "make test -u all", "monkey: bananas-and-more", begin_only := "Refuse a brief that holds -----BEGIN PRIVATE " + "KEY----- and say so."]
    changed = [text for text in kept if text != begin_only and monitor.redact(text) != text] + ([begin_only] if "and say so." not in monitor.redact(begin_only) else [])
    check("redact: ordinary text that only resembles one is left alone", not changed, str(changed))
    once = [monitor.redact(text) for _, text, _ in shapes]
    check("redact: a second pass changes nothing, and no line is lost", [monitor.redact(t) for t in once] == once and all(a.count("\n") == t.count("\n") for a, (_, t, _) in zip(once, shapes)))

    # One made-up run that carries each secret everywhere a record, a log or a report can.
    everything = "\n".join(text for _, text, _ in shapes)
    flat = " ".join(text.replace("\n", "\\n") for name, text, _ in shapes if "cut off" not in name)
    log = "\n".join(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": text}}) for _, text, _ in shapes)
    run_id = "20260310-080000-secrets"
    with tempfile.TemporaryDirectory() as other:
        d = write_run(other, run_id, engine="codex", started=(now - dt.timedelta(hours=7)).isoformat(), status="finished", verdict="rework", kind="code", repo="/x/app", task=flat, why=flat, note=flat, errors=[flat],
                      checks=[{"command": flat}], check_runs=[{"results": [{"command": " ".join(["curl", "-u", "admin:" + shapes[0][2] + "0000", "x"]), "exit": 1}]}], followups=[{"n": 1, "status": "finished"}])
        files = {"brief.md": everything, "final.md": everything, "followup-1.md": everything, "followup-1.final.md": everything, "events.jsonl": log, "followup-1.events.jsonl": log,
                 "stderr.log": everything, "followup-1.stderr.log": everything, "applied.patch": "diff --git a/x b/x\n" + "\n".join("+" + line for line in everything.splitlines())}
        for name, text in files.items():
            with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                f.write(text)
        received = json.dumps(monitor.run_detail(other, run_id, alive=alive)) + json.dumps(monitor.load_runs(other, now=now, alive=alive))
        sent = monitor.ask_material(other, "30d", now=now, alive=alive)[0]
    secrets = sorted({secret for _, _, secret in shapes})
    check("redact: no secret in a title, reason, note, error, check, brief, report, patch or log reaches the page", "[redacted" in received and not [s for s in secrets if s in received], str([(s, received[max(0, received.index(s) - 60):received.index(s) + 20]) for s in secrets if s in received])[:400])
    check("redact: no secret in a title or a note reaches the model", "[redacted" in sent and not [s for s in secrets if s in sent], str([s for s in secrets if s in sent]))


def rounds_checks(now, alive):
    """One run of two rounds: 10 minutes of work, 3 hours until it was sent back, 10 more minutes, and
    the verdict 5 minutes later. The agent worked 20 minutes and the finished work waited 185."""
    at = lambda hour, minute: now.replace(hour=hour, minute=minute).isoformat()  # noqa: E731
    message = lambda text: json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": text}}) + "\n"  # noqa: E731
    run_id, single, unsaid = "20260310-090000-twice", "20260310-090000-once", "20260310-090000-unsaid"
    with tempfile.TemporaryDirectory() as home:
        d = write_run(home, run_id, engine="codex", status="finished", verdict="rework", kind="code", repo="/x/app", started=at(9, 0), ended=at(9, 10), metrics={"elapsed_seconds": 12000, "delivery_seconds": 12300, "interventions": 1},
                      followups=[{"n": 1, "status": "finished", "started": at(12, 10), "ended": at(12, 20)}])
        for name, text in {"events.jsonl": message("ROUND-1 message"), "stderr.log": "ROUND-1 stderr\n", "followup-1.events.jsonl": message("ROUND-2 message"), "followup-1.stderr.log": "ROUND-2 stderr\n",
                           "followup-2.events.jsonl": message("ROUND-3 still running"), "followup-10.events.jsonl": "".join(message(f"ROUND-11 line {i}") for i in range(400))}.items():
            with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                f.write(text)
        write_run(home, single, engine="grok", status="finished", verdict="pass", kind="code", repo="/x/app", started=at(9, 0), ended=at(9, 30), metrics={"elapsed_seconds": 1800, "delivery_seconds": 2400})
        write_run(home, unsaid, engine="claude", status="finished", verdict="pass", kind="code", repo="/x/app", started=at(9, 0), metrics={"elapsed_seconds": 3600, "delivery_seconds": 3660}, followups=[{"n": 1, "status": "finished"}])
        data = monitor.load_runs(home, now=now, alive=alive)
        by = {r["id"]: r for r in data["runs"]}
        check("rounds: time between rounds is waiting, not the agent's work", (by[run_id]["dur"], by[run_id]["wait"]) == (20, 185), str(by[run_id]))
        check("rounds: a run of one round, and one whose rounds have no times, keep their numbers", [(by[k]["dur"], by[k]["wait"]) for k in (single, unsaid)] == [(30, 10), (60, 1)], str(by))
        sheet = monitor.ask_material(home, "24h", now=now, alive=alive)[0]
        check("rounds: the sheet for a question splits the same time the same way", "agents working 110 min; finished work waiting for review 196 min (64% of the total)" in sheet, next((line for line in sheet.splitlines() if line.startswith("Time from")), ""))
        check("rounds: Insights states the same share", "Waiting was 64% of" in page_numbers(data)["24h"]["findings"][0][0], str(page_numbers(data)["24h"]["findings"]))
        det = monitor.run_detail(home, run_id, alive=alive)
        check("rounds: the story says how long it waited between rounds and after the last", [s["d"] for s in det["steps"] if s["t"] == "Waited for review"] == ["5 min from the last return to the verdict, and 180 min between rounds."], str(det["steps"]))
        log = [line["m"] for line in det["lines"]]
        marks = [log.index(m) if m in log else -1 for m in ("Round 1", "ROUND-1 message", "ROUND-1 stderr", "Round 2", "ROUND-2 message", "ROUND-2 stderr", "Round 3", "ROUND-3 still running", "Round 11", "ROUND-11 line 0", "ROUND-11 line 399")]
        check("rounds: the log has every round in order, each with its errors, and the last one's end", -1 not in marks and marks == sorted(marks) and len(log) < 200, str(marks))


def page_checks(port):
    """The served page must work with no network: nothing in it points at another host."""
    status, headers, body = fetch(port, "/")
    html = body.decode("utf-8")
    outside = re.findall(r"""(?:src|href)\s*=\s*["']?(?:https?:)?//[^"' >]*""", html) + re.findall(r"url\(\s*['\"]?(?:https?:)?//[^)]*", html)
    check("page: the served page asks no other host for anything", status == 200 and not outside and 'href="/fonts/fonts.css"' in html, str(outside)[:200])
    policy = headers.get("content-security-policy", "")
    rules = dict((part.split()[0], part.split()[1:]) for part in policy.split(";") if part.strip())
    check("page: the browser is told to load from this server only", rules.get("default-src") == ["'self'"] and rules.get("font-src") == ["'self'"] and rules.get("connect-src") == ["'self'"]
          and not re.search(r"https?:|\*", policy), policy)
    # What the page's source asks Google Fonts for is what must be here: every family at every weight.
    source = open(PAGE, encoding="utf-8").read()
    link = re.search(r'https://fonts\.googleapis\.com/css2\?([^"]*)', source).group(1).replace("&amp;", "&")
    wanted = set()
    for part in link.split("&"):
        if part.startswith("family="):
            name, _, axes = part[len("family="):].partition(":")
            weights = [spec.split(",")[-1] for spec in axes.partition("@")[2].split(";")] if axes else ["400"]
            wanted.update((name.replace("+", " "), weight) for weight in weights)
    status, headers, body = fetch(port, "/fonts/fonts.css")
    css = body.decode("utf-8")
    faces = [(re.search(r"font-family:\s*'([^']+)'", face).group(1), re.search(r"font-weight:\s*(\d+)", face).group(1), re.search(r"url\(([^)]+)\)", face).group(1))
             for face in re.findall(r"@font-face\s*\{(.*?)\}", css, re.S)]
    have = {(family, weight) for family, weight, _ in faces}
    check("page: every typeface and weight the page asks for is in the local stylesheet", status == 200 and len(wanted) >= 4 and wanted <= have, f"missing {sorted(wanted - have)}")
    files = sorted({url for _, _, url in faces})
    served = [(url, ) + fetch(port, url)[::2] for url in files]
    check("page: each font file the stylesheet names is served from this computer", bool(files) and all(url.startswith("/fonts/") and status == 200 and data[:4] == b"wOF2" for url, status, data in served),
          str([(url, status) for url, status, _ in served if status != 200])[:200])
    check("page: fonts are sent as fonts", fetch(port, files[0])[1].get("content-type") == "font/woff2" if files else False)
    reach = [fetch(port, path)[0] for path in ("/fonts/../server.py", "/fonts/..%2fserver.py", "/fonts/server.py", "/fonts/OFL-sora.txt", "/fonts/")]
    check("page: the fonts path serves fonts and nothing else", reach == [404] * 5, str(reach))


def ask_checks(home, now, alive):
    beta, old = "20260309-090000-beta", "20260101-090000-old"
    sheet, ids = monitor.ask_material(home, "30d", now=now, alive=alive)
    check("ask: the sheet counts the made-up records", "All: 7 runs; passed first time 1 of 3 (33%) judged; reworked 1; failed 1; no verdict 3; running now 1" in sheet, sheet.splitlines()[2])
    check("ask: today's range holds today's runs only", sorted(i.split("-")[-1] for i in monitor.ask_material(home, "24h", now=now, alive=alive)[1]) == ["alive", "alpha", "dead", "dry", "open"])
    check("ask: a secret in a verdict note never reaches the model", "abcdefgh12345678" not in sheet and "[redacted" in sheet)

    seen = []

    def fake(replies):
        replies = list(replies)

        def call(system, prompt, model):
            seen.append(prompt)
            reply = replies.pop(0) if len(replies) > 1 else replies[0]
            if isinstance(reply, Exception):
                raise reply
            return reply
        return call

    good = {"answer": f"Codex code missed 1 of 2, see {beta}.", "runs": [beta, "not-a-run", old, beta]}
    asker = monitor.Asker(home, call=fake([good]), model="test", alive=alive)
    code, body = asker.ask("  Why did   Codex miss? ", "30d", now=now)
    check("ask: only ids of runs in the range come back, once each", code == 200 and body["runs"] == [beta], str(body))
    check("ask: a run id is taken out of the sentence", beta not in body["answer"] and "one run" in body["answer"])
    check("ask: numbers that stand in the sheet pass", body["unchecked"] == [])
    check("ask: the question reaches the model trimmed", seen[-1].endswith("QUESTION: Why did Codex miss?"))
    n = len(seen)
    asker.ask("Why did Codex miss?", "30d", now=now)
    check("ask: the same question on the same records is not sent twice", len(seen) == n)
    other = asker.ask("Why did Codex miss?", "24h", now=now)
    check("ask: the same question on another range is sent, with that range's runs", len(seen) > n and other[1]["of"] == 5, f"{len(seen)} vs {n}: {other}")

    n = len(seen)
    asker = monitor.Asker(home, call=fake([{"answer": "97% of runs passed.", "runs": []}, {"answer": "1 of 3 passed.", "runs": []}]), model="test", alive=alive)
    code, body = asker.ask("How many passed?", "30d", now=now)
    check("ask: an invented number gets one more try, and the corrected answer is kept", len(seen) == n + 2 and body["answer"] == "1 of 3 passed." and body["unchecked"] == [] and "97" in seen[-1], str(body))
    n = len(seen)
    asker = monitor.Asker(home, call=fake([{"answer": "97% of runs passed.", "runs": []}]), model="test", alive=alive)
    code, body = asker.ask("How many passed?", "30d", now=now)
    check("ask: a number still invented after the second try is flagged, with no third try", len(seen) == n + 2 and body["unchecked"] == ["97"], str(body))
    check("ask: the count of cited runs is a number the answer may state", monitor.unknown_numbers("These 41 runs.", "sheet 5", [], ["x"] * 41) == [] and monitor.unknown_numbers("These 41 runs.", "sheet 5", [], []) == ["41"])
    check("ask: digits inside a run id do not make a number known", monitor.unknown_numbers("It took 090000 min.", "x 20260309-090000-beta | 3", [beta], []) == ["090000"])

    n = len(seen)
    asker = monitor.Asker(home, call=fake([monitor.AskError("quota"), good]), model="test", alive=alive)
    code, body = asker.ask("Q?", "30d", now=now)
    check("ask: a usage limit is reported as one", code == 503 and body["error"] == "quota" and "usage limit" in body["message"], str(body))
    code, body = asker.ask("Q?", "30d", now=now)
    check("ask: a failure is not remembered as the answer", code == 200 and len(seen) == n + 2)
    asker.lock.acquire()
    code, body = asker.ask("Another?", "30d", now=now)
    asker.lock.release()
    check("ask: a second question while one is being answered is refused", code == 429 and len(seen) == n + 2, str(body))
    n = len(seen)
    off = monitor.Asker(home, call=fake([good]), model="test", enabled=False, alive=alive)
    check("ask: switched off, nothing is sent", off.ask("Q?", "30d", now=now)[0] == 503 and not off.available() and len(seen) == n)
    check("ask: an empty question or an unknown range is refused before anything is sent", asker.ask("   ", "30d")[0] == 400 and asker.ask("Q?", "1y")[0] == 400 and asker.ask(None, "30d")[0] == 400 and len(seen) == n)

    captured = {}
    real_run, real_which = monitor.subprocess.run, monitor.shutil.which

    def fake_run(cmd, **kw):
        captured.update(cmd=cmd, env=kw.get("env"), input=kw.get("input"))
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"is_error": False, "structured_output": {"answer": "ok", "runs": []}}), stderr="")
    os.environ["ANTHROPIC_API_KEY"] = "made-up-value"
    monitor.subprocess.run, monitor.shutil.which = fake_run, lambda name: "/made/up/claude"
    try:
        out = monitor.claude_call("SYS", "PROMPT", "haiku")
        monitor.subprocess.run = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, stdout=json.dumps({"is_error": True, "result": "You've hit your usage limit"}), stderr="")
        try:
            monitor.claude_call("SYS", "PROMPT", "haiku")
            limit = ""
        except monitor.AskError as exc:
            limit = exc.kind
    finally:
        monitor.subprocess.run, monitor.shutil.which = real_run, real_which
        del os.environ["ANTHROPIC_API_KEY"]
    cmd = captured["cmd"]
    after = lambda flag: cmd[cmd.index(flag) + 1] if flag in cmd else None  # noqa: E731
    check("ask: a key in the environment is not passed on, so the plan is used and not paid API", "ANTHROPIC_API_KEY" not in captured["env"] and "PATH" in captured["env"])
    check("ask: the model runs with no tools, no settings and no saved session", out == {"answer": "ok", "runs": []} and after("--tools") == "" and after("--setting-sources") == "" and "--no-session-persistence" in cmd and "--strict-mcp-config" in cmd and captured["input"] == "PROMPT")
    check("ask: the command's usage-limit reply is recognised", limit == "quota")

    server = monitor.LocalServer(("127.0.0.1", 0), monitor.Handler)
    port = server.server_address[1]
    keep = (monitor.Handler.home, monitor.Handler.hosts, monitor.Handler.asker)
    monitor.Handler.home, monitor.Handler.hosts = home, (f"127.0.0.1:{port}",)
    monitor.Handler.asker = monitor.Asker(home, call=fake([good]), model="test", alive=alive, clock=lambda: now)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        js = {"Content-Type": "application/json"}
        payload = json.dumps({"q": "Q?", "range": "30d"})
        n = len(seen)
        refused = [post(port, payload, dict(js, Origin="https://example.com"))[0], post(port, payload, dict(js, Host="evil.test"))[0], post(port, "q=Q", {"Content-Type": "application/x-www-form-urlencoded"})[0], post(port, payload, {"Content-Type": "text/plain"})[0]]
        check("ask: another site, another host name and a plain form post are refused, and nothing is sent", refused == [403, 403, 415, 415] and len(seen) == n, str(refused))
        status, text = post(port, payload, dict(js, Origin=f"http://127.0.0.1:{port}"))
        check("ask: the page's own request is answered", status == 200 and json.loads(text)["runs"] == [beta], text[:120])
        page_checks(port)
    finally:
        server.shutdown()
        server.server_close()
        monitor.Handler.home, monitor.Handler.hosts, monitor.Handler.asker = keep

    page = ask_page(dict(monitor.load_runs(home, now=now, alive=alive), ask=True))
    check("ask: the question box shows only with real records and questions on", page["on"] is True and page["off"] is False and page["sample"] is False, str(page))
    check("ask: the page shows the answer, its runs and the flagged number", page["answer"] == "THE ANSWER" and page["show"] and page["label"] == "Show the 2 runs" and "97" in page["warn"], str(page))
    check("ask: the answer's link lights exactly its runs in History", page["lit"] == 2 and page["who"] == "Behind the answer.", str(page))
    check("ask: an answer for one range is not shown on another", page["otherRange"] != "THE ANSWER" and page["otherShow"] is False, str(page))
    check("ask: while waiting the page says how many runs are being read, and a preset clears the answer", page["wait"] == "Reading 7 runs." and page["afterPick"] is None, str(page))


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def launcher_checks(home):
    """Drive the aaron-ui command against a made-up records folder on a spare port."""
    with tempfile.TemporaryDirectory() as state:
        env = dict(os.environ, XDG_STATE_HOME=state)
        port = free_port()

        def ui(*args):
            res = subprocess.run([sys.executable, LAUNCHER, *args, "--port", str(port)], capture_output=True, text=True, env=env, timeout=30)
            return res.returncode, (res.stdout + res.stderr).strip()

        def ping():
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=2) as res:
                    return json.loads(res.read().decode())
            except Exception:
                return None

        code, text = ui("status")
        check("launcher: status says not running when nothing is", code == 1 and text == "Not running.", text)
        check("launcher: stop with nothing running is not an error", ui("stop") == (0, "Not running."))
        try:
            code, text = ui("--no-open", "--home", home, "--no-ask")
            first = ping()
            check("launcher: it starts the monitor and prints the address", code == 0 and text.splitlines()[-1] == f"http://127.0.0.1:{port}/" and bool(first) and first["app"] == "aaron-dispatch-monitor" and first["home"] == home and first["ask"] is False, text)
            code, text = ui("insights", "--no-open")
            again = ping()
            check("launcher: a second call reuses the running monitor and can name a view", code == 0 and text.splitlines()[-1] == f"http://127.0.0.1:{port}/?view=insights" and bool(first) and bool(again) and again["pid"] == first["pid"] and "Started" not in text, text)
            code, text = ui("status")
            check("launcher: status reports the running monitor", code == 0 and text.startswith(f"Running at http://127.0.0.1:{port}/") and "questions off" in text, text)
        finally:
            code, text = ui("stop")
        check("launcher: stop ends the monitor it found", code == 0 and text == "Stopped." and ping() is None, text)

        # With slow DNS, a name lookup can outlast the time the launcher waits for the monitor.
        # Here any lookup ends the process that asks, so one made before listening fails at once.
        with open(os.path.join(state, "sitecustomize.py"), "w") as f:
            f.write("import os, socket\n\ndef lookup(*args):\n    os.write(2, b'A host name was looked up.\\n')\n    os._exit(7)\n\nsocket.gethostbyaddr = lookup\n")
        env["PYTHONPATH"] = state
        trap = subprocess.run([sys.executable, "-c", "import socket; socket.getfqdn('127.0.0.1')"], capture_output=True, env=env, timeout=30)
        try:
            code, text = ui("--no-open", "--home", home, "--no-ask")
            check("launcher: the monitor starts without looking up a host name", trap.returncode == 7 and code == 0 and bool(ping()), f"{trap.returncode} {text}")
        finally:
            ui("stop")
            del env["PYTHONPATH"]

        other = monitor.LocalServer(("127.0.0.1", port), type("Other", (monitor.BaseHTTPRequestHandler,), {"do_GET": lambda self: (self.send_response(200), self.send_header("Content-Length", "2"), self.end_headers(), self.wfile.write(b"hi")), "log_message": lambda *a: None}))
        threading.Thread(target=other.serve_forever, daemon=True).start()
        try:
            opened = ui("--no-open", "--home", home)
            stopped = ui("stop")
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2) as res:
                alive = res.read() == b"hi"
            check("launcher: another program on the port is neither reused nor stopped", opened[0] != 0 and "another program" in opened[1] and stopped[0] == 1 and "nothing was stopped" in stopped[1] and alive, f"{opened} {stopped}")
        finally:
            other.shutdown()
            other.server_close()


def made_up_records():
    now = dt.datetime(2026, 3, 10, 15, 0).astimezone()
    iso = lambda days, hour=9: (now.replace(hour=hour, minute=0) - dt.timedelta(days=days)).isoformat()  # noqa: E731
    with tempfile.TemporaryDirectory() as home:
        write_run(home, "20260310-090000-alpha", engine="codex", started=iso(0), status="finished", verdict="pass", kind="code", repo="/x/app",
                  metrics={"elapsed_seconds": 600, "delivery_seconds": 4200, "interventions": 0}, checks=[{"command": "make test"}])
        d = write_run(home, "20260309-090000-beta", engine="codex", started=iso(1), status="finished", verdict="rework", kind="code", repo="/x/app",
                      metrics={"elapsed_seconds": 1200, "delivery_seconds": 1260, "interventions": 2}, note=f"token={FAKE_TOKEN} leaked",
                      followups=[{"n": 1, "started": iso(1, 10), "ended": iso(1, 11), "status": "finished"}])
        with open(os.path.join(d, "applied.patch"), "w") as f:
            f.write("diff --git a/a.py b/a.py\n--- a/a.py\n+++ b/a.py\n@@ -1 +1,2 @@\n-old\n+new\n+more\ndiff --git a/b.py b/b.py\n+++ b/b.py\n+x\n")
        with open(os.path.join(d, "brief.md"), "w") as f:
            f.write(f"Do the thing. key {FAKE_KEY} must not show.\n")
        with open(os.path.join(d, "events.jsonl"), "w") as f:
            f.write(json.dumps({"type": "item.completed", "item": {"type": "command_execution", "command": "make test", "exit_code": 2}}) + "\nnot json\n")
        write_run(home, "20260308-090000-gamma", engine="grok", started=iso(2), status="finished", verdict="fail", kind="review", repo="/x/site")
        write_run(home, "20260310-100000-alive", engine="grok", started=iso(0, 10), status="running", pid=111, repo="/x/site")
        write_run(home, "20260310-110000-dead", engine="grok", started=iso(0, 11), status="running", pid=222, repo="/x/site")
        write_run(home, "20260310-120000-dry", engine="claude", started=iso(0, 12), status="unavailable", verdict="unavailable", repo="/x/site")
        write_run(home, "20260310-130000-open", engine="claude", started=iso(0, 13), status="finished", repo="/x/site")
        write_run(home, "20260101-090000-old", engine="claude", started=iso(40), status="finished", verdict="pass", repo="/x/site")
        os.makedirs(os.path.join(home, "runs", "broken"))
        with open(os.path.join(home, "runs", "broken", "meta.json"), "w") as f:
            f.write("{not json")
        alive = lambda pid: pid == 111  # noqa: E731
        data = monitor.load_runs(home, now=now, alive=alive)
        by = {r["id"].split("-")[-1]: r for r in data["runs"]}
        check("made-up: a run older than 30 days and a broken record are left out", set(by) == {"alpha", "beta", "gamma", "alive", "dead", "dry", "open"}, str(sorted(by)))
        check("made-up: verdicts map to pass, rework, fail", [by[k]["v"] for k in ("alpha", "beta", "gamma")] == ["pass", "rework", "fail"])
        check("made-up: running with a live process is live", by["alive"]["v"] == "live")
        check("made-up: running with a dead process is not live", by["dead"]["v"] == "none" and "stopped" in by["dead"]["none"])
        check("made-up: out of quota and unreviewed are told apart", by["dry"]["none"] == "the agent was out of quota" and by["open"]["none"] == "not reviewed yet")
        check("made-up: wait is delivery minus elapsed, in minutes", by["alpha"]["wait"] == 60 and by["beta"]["wait"] == 1 and by["gamma"]["wait"] is None)
        check("made-up: today is the last day bucket, yesterday the one before", 29 <= by["alpha"]["at"] < 30 and 28 <= by["beta"]["at"] < 29)
        check("made-up: engines are ordered by how many runs they took", data["engines"] == ["Grok", "Claude", "Codex"], str(data["engines"]))
        det = monitor.run_detail(home, "20260309-090000-beta", alive=alive)
        text = json.dumps(det)
        check("made-up: patch files are counted by added and removed lines", det["files"] == [{"path": "a.py", "p": 2, "m": 1}, {"path": "b.py", "p": 1, "m": 0}], str(det["files"]))
        check("made-up: keys and tokens are hidden in what the page receives", FAKE_KEY[:11] not in text and FAKE_TOKEN not in text and "[redacted" in text)
        check("made-up: a failing command shows in the log with its exit code", any("make test" in l["m"] and "exit 2" in l["m"] and l["tone"] == "warn" for l in det["lines"]))
        check("made-up: the story has the send-back and the second round", [s["t"] for s in det["steps"]][:1] == ["Brief sent"] and "Sent back" in [s["t"] for s in det["steps"]] and "Round 2" in [s["t"] for s in det["steps"]])
        check("made-up: a neighbour with no patch says so", monitor.run_detail(home, "20260310-090000-alpha", alive=alive)["diffNote"] == "No patch was kept for this run.")
        check("made-up: a path outside the runs folder is refused", all(monitor.run_detail(home, bad) is None for bad in ("..", "../runs", "a/b", ".hidden", "missing-run")))
        page = page_numbers(data)["30d"]
        check("made-up: the page says 1 of 3 passed and draws 7 dots", page["hline"] == "1 of 3 passed." and page["wallDots"] == 7 and page["livePct"] == 33, json.dumps(page)[:200])
        redaction_checks(now, alive)
        rounds_checks(now, alive)
        ask_checks(home, now, alive)
        launcher_checks(home)


def real_records(home):
    now = dt.datetime.now().astimezone()
    first_day = (now - dt.timedelta(days=29)).date()
    raw = []
    for path in glob.glob(os.path.join(home, "runs", "*", "meta.json")):
        try:
            m = json.load(open(path, encoding="utf-8", errors="replace"))
            day = dt.datetime.fromisoformat(m["started"]).astimezone().date()
        except Exception:
            continue
        if first_day <= day <= now.date():
            raw.append((m, day))
    verdicts = collections.Counter(m.get("verdict") for m, _ in raw)
    judged = verdicts["pass"] + verdicts["rework"] + verdicts["fail"]
    # A run still in progress is drawn but not counted as handed out and done: find those with ps,
    # not with the monitor's own test.
    in_progress = {id(m) for m, _ in raw if m.get("status") == "running" and isinstance(m.get("pid"), int)
                   and subprocess.run(["ps", "-p", str(m["pid"])], capture_output=True).returncode == 0}
    ended = len(raw) - len(in_progress)
    week = [m for m, day in raw if day >= (now - dt.timedelta(days=6)).date()]
    week_ended = sum(id(m) not in in_progress for m in week)
    week_judged = [m for m in week if m.get("verdict") in ("pass", "rework", "fail")]
    today = [m for m, day in raw if day == now.date()]
    data = monitor.load_runs(home, now=now)
    states = collections.Counter(r["v"] for r in data["runs"])
    check(f"real: the service returns every record of the last 30 days ({len(raw)})", len(data["runs"]) == len(raw), f"{len(data['runs'])} vs {len(raw)}")
    check("real: pass, rework and fail counts equal the verdicts in the records", (states["pass"], states["rework"], states["fail"]) == (verdicts["pass"], verdicts["rework"], verdicts["fail"]), f"{dict(states)} vs {dict(verdicts)}")
    engines = collections.Counter(m.get("engine") for m, _ in raw)
    check("real: the runs shown as running are the records whose process is alive", states["live"] == len(in_progress), f"{states['live']} vs {len(in_progress)}")
    check("real: runs per agent equal the records", sorted(collections.Counter(r["e"] for r in data["runs"]).values()) == sorted(engines.values()))
    page = page_numbers(data)
    check("real: History, 30 days, prints passed of judged from the records", page["30d"]["hline"] == f"{verdicts['pass']} of {judged} passed.", page["30d"]["hline"])
    check("real: History draws one dot per record", page["30d"]["wallDots"] == len(raw) and page["7d"]["wallDots"] == len(week) and page["24h"]["wallDots"] == len(today), f"{page['30d']['wallDots']}/{page['7d']['wallDots']}/{page['24h']['wallDots']} vs {len(raw)}/{len(week)}/{len(today)}")
    want = round(100 * sum(m["verdict"] == "pass" for m in week_judged) / len(week_judged)) if week_judged else 0
    check("real: Live, 7 days, shows the same run count and pass rate", page["7d"]["liveRuns"] == week_ended and abs(page["7d"]["livePct"] - want) <= 1, f"{page['7d']['liveRuns']} runs {page['7d']['livePct']}% vs {week_ended} runs {want}%")
    flow = dict(page["30d"]["outcomes"])
    check("real: Flow outcomes add up to the records", flow.get("Passed") == str(verdicts["pass"]) and sum(int(v) for v in flow.values()) == ended, f"{flow} vs {ended} ended")
    m = re.match(r"You handed out (\d+) runs\. (\d+)% passed first time\.", page["30d"]["flowLine"])
    check("real: the Flow sentence states the same total and rate", bool(m) and int(m.group(1)) == ended and abs(int(m.group(2)) - round(100 * verdicts["pass"] / judged)) <= 1, page["30d"]["flowLine"])
    for key, group in (("30d", [m for m, _ in raw]), ("7d", week), ("24h", today)):
        vs = collections.Counter(m.get("verdict") for m in group)
        want_line = f"All: {len(group)} runs; passed first time {vs['pass']} of {vs['pass'] + vs['rework'] + vs['fail']} "
        sheet, ids = monitor.ask_material(home, key, now=now)
        check(f"real: the {key} sheet sent with a question states the recounted totals", want_line in sheet and len(ids) == len(group) and f"reworked {vs['rework']}; failed {vs['fail']};" in sheet.splitlines()[2], sheet.splitlines()[2][:110])
    check("real: the last History column is today's date", page["30d"]["labels"][-1] == str(now.day) and len(page["30d"]["labels"]) == 30)
    for key in ("7d", "30d"):
        check(f"real: each {key} finding lights exactly its runs in History", page[key]["marks"] == [n for _, n in page[key]["findings"]], f"{page[key]['marks']} vs {page[key]['findings']}")
    with_patch = [m for m, _ in raw if glob.glob(os.path.join(home, "runs", str(m["id"]), "*.patch"))][-2:]
    with_followup = [m for m, _ in raw if m.get("followups")][-2:]
    for m in with_patch + with_followup + [mm for mm, _ in raw[-2:]]:
        det = monitor.run_detail(home, str(m["id"]))
        ok = det is not None and det["steps"] and det["brief"] and det["lines"]
        patches = sorted(glob.glob(os.path.join(home, "runs", str(m["id"]), "*.patch")))
        if ok and patches:
            first = os.path.join(home, "runs", str(m["id"]), "applied.patch")
            src = first if os.path.isfile(first) else patches[0]
            ok = len(det["files"]) == sum(1 for line in open(src, encoding="utf-8", errors="replace") if line.startswith("diff --git "))
        if ok and m.get("followups"):
            ok = sum(1 for s in det["steps"] if s["t"].startswith("Round ")) == 1 + len(m["followups"])
        check("real: one run's detail matches its files", bool(ok))
    print(f"\nreal records in the last 30 days: {len(raw)}; verdicts {dict(verdicts)}; today {len(today)}, last 7 days {len(week)}")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--records", nargs="?", const=monitor.default_home(), metavar="DIR",
                    help="also recount the records in a dispatch state directory (default: the engine's own)")
    args = ap.parse_args()
    made_up_records()
    if args.records:
        real_records(args.records)
    print("\n" + (f"{len(FAILED)} check(s) FAILED" if FAILED else "all checks passed"))
    sys.exit(1 if FAILED else 0)


if __name__ == "__main__":
    main()
