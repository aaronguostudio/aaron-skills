"""The dispatch monitor as it is served: the server's refusals, and the page in a real browser.

Everything is made up and dated relative to now. The server checks need only Python. The browser
check runs monitor_page.mjs through the Playwright in packages/demo/capture, and skips when that is
not installed unless AARON_REQUIRE_BROWSER=1.

Expected numbers are worked out by hand from FIXTURE (Python) and written as literals here and in
monitor_page.mjs: 8 runs, 5 with a verdict, of which 3 passed, 1 needed rework and 1 failed (60%
passed first time). Run lengths in minutes are 3 5 10 20 30 40 60 90, so the median is 30. Three
runs have a delivery time: 10+30+90 = 130 minutes of work and 5+15+20 = 40 of waiting, 24%.
"""
import contextlib
import datetime as dt
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

import support  # noqa: F401  (puts the package on sys.path)
from aaron_dispatch.monitor import server as monitor

SCRIPT = Path(__file__).resolve().with_name("monitor_page.mjs")
HOSTILE = "</script><script>window.__xss=1</script>"
INSTALL = "cd packages/demo/capture && npm ci && npx playwright install chromium"
# name, days ago, minute after noon, engine, status, verdict, title, elapsed s, delivery s
FIXTURE = [
    ("alpha", 4, 0, "codex", "finished", "pass", "Alpha task", 600, 900),
    ("beta", 4, 10, "codex", "finished", "rework", "Beta task", 1800, 2700),
    ("gamma", 3, 0, "claude", "finished", "fail", "Gamma task", 5400, 6600),
    ("delta", 3, 10, "claude", "finished", "pass", "Delta task", 1200, None),
    ("zeta", 2, 0, "codex", "failed", None, "Zeta task", 180, None),
    ("eta", 2, 10, "claude", "timeout", None, "Eta task", 300, None),
    ("theta", 1, 0, "codex", "running", None, "Theta task", 3600, None),
    ("epsilon", 1, 10, "codex", "finished", "pass", HOSTILE, 2400, None),
]


def write_run(runs, name, days, minute, engine, status, verdict, title, elapsed, delivery, pid=None):
    start = dt.datetime.now().astimezone().replace(hour=12, minute=minute, second=0, microsecond=0) - dt.timedelta(days=days)
    metrics = {"elapsed_seconds": elapsed, **({"delivery_seconds": delivery} if delivery else {})}
    meta = {"id": start.strftime("%Y%m%d-%H%M%S-") + name, "started": start.isoformat(), "engine": engine, "status": status,
            "task": title, "kind": "code", "repo": "/made/up/app", "metrics": metrics}
    meta.update({"verdict": verdict} if verdict else {}, **({"pid": pid} if pid else {}))
    path = Path(runs) / meta["id"]
    path.mkdir(parents=True)
    (path / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return path


def write_fixture(home):
    child = subprocess.Popen([sys.executable, "-c", "pass"])
    child.wait()  # its pid is now the pid of a process that has ended
    for row in FIXTURE:
        write_run(Path(home) / "runs", *row, pid=child.pid if row[4] == "running" else None)


class Standin:
    """Stands in for the model: records what it is asked."""
    def __init__(self):
        self.calls = []

    def available(self):
        return True

    def ask(self, question, key):
        self.calls.append((question, key))
        return 200, {"answer": "stand-in", "runs": [], "unchecked": []}


@contextlib.contextmanager
def serving(home, asker):
    handler = type("Served", (monitor.Handler,), {"home": str(home), "asker": asker, "hosts": ()})
    server = monitor.LocalServer(("127.0.0.1", 0), handler)
    port = server.server_address[1]
    handler.hosts = (f"127.0.0.1:{port}", f"localhost:{port}")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield port
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


def request(port, method, path, body=None, headers=None, host=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    conn.putrequest(method, path, skip_host=True)
    conn.putheader("Host", host or f"127.0.0.1:{port}")
    for key, value in (headers or {}).items():
        conn.putheader(key, value)
    if body is not None:
        conn.putheader("Content-Length", str(len(body)))
    conn.endheaders(body)
    res = conn.getresponse()
    data = res.read().decode("utf-8")
    conn.close()
    return res.status, {k.lower(): v for k, v in res.getheaders()}, data


class Served(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.home = Path(tmp.name) / "state"
        write_fixture(cls.home)
        server = contextlib.ExitStack()
        cls.addClassCleanup(server.close)
        cls.port = server.enter_context(serving(cls.home, monitor.Asker(str(cls.home), enabled=False)))


@unittest.skipIf(os.name == "nt", "the dispatch engine and its monitor are POSIX-only")
class MonitorServer(Served):
    def test_a_foreign_host_gets_403_and_no_records(self):
        for path in ("/", "/api/runs"):
            with self.subTest(path=path):
                status, _, body = request(self.port, "GET", path, host="elsewhere.example")
                self.assertEqual(status, 403)
                self.assertNotIn("Alpha task", body)
                self.assertNotIn("alpha", body)
                for host in (f"127.0.0.1:{self.port}", f"localhost:{self.port}"):  # the same request, from the right place
                    status, _, body = request(self.port, "GET", path, host=host)
                    self.assertEqual(status, 200)
                    self.assertIn("Alpha task", body)

    def test_the_policy_forbids_base_forms_and_framing(self):
        for path in ("/", "/api/runs"):
            with self.subTest(path=path):
                policy = request(self.port, "GET", path)[1]["content-security-policy"]
                rules = {part.split()[0]: part.split()[1:] for part in policy.split(";") if part.strip()}
                for rule in ("base-uri", "form-action", "frame-ancestors"):
                    self.assertEqual(rules.get(rule), ["'none'"], rule)

    def test_runs_that_stopped_without_a_verdict_say_why(self):
        rows = {r["title"]: r for r in json.loads(request(self.port, "GET", "/api/runs")[2])["runs"]}
        self.assertEqual({t: rows[t]["none"] for t in ("Zeta task", "Eta task", "Theta task")},
                         {"Zeta task": "the agent failed", "Eta task": "timed out", "Theta task": "stopped without a result"})
        self.assertEqual(rows["Alpha task"]["v"], "pass")
        for status, reason in (("setup_failed", "setup failed"), ("finished", "not reviewed yet")):
            self.assertEqual(monitor.outcome({"status": status}), ("none", reason))

    def test_a_run_folder_that_links_outside_runs_is_not_followed(self):
        with tempfile.TemporaryDirectory() as tmp:
            runs = Path(tmp) / "state" / "runs"
            write_run(runs, "real", 1, 0, "codex", "finished", "pass", "Real task", 60, None)
            outside = write_run(Path(tmp) / "elsewhere", "secret", 1, 5, "codex", "finished", "pass", "Secret task", 60, None)
            (runs / "linked").symlink_to(outside, target_is_directory=True)
            self.assertIsNotNone(monitor.run_detail(str(runs.parent), next(p.name for p in runs.iterdir() if p.name.endswith("real"))))
            self.assertIsNone(monitor.run_detail(str(runs.parent), "linked"))

    def test_pid_alive_follows_a_real_process(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        try:
            self.assertIs(monitor.pid_alive(child.pid), True)
        finally:
            child.terminate()
            child.wait()
        self.assertIs(monitor.pid_alive(child.pid), False)
        self.assertIs(monitor.pid_alive(None), False)

    def test_a_question_over_4096_bytes_never_reaches_the_asker(self):
        asker = Standin()
        json_type = {"Content-Type": "application/json"}
        with tempfile.TemporaryDirectory() as tmp, serving(Path(tmp), asker) as port:
            def ask(size):
                pad = size - len(b'{"q":"","range":"7d"}')
                return request(port, "POST", "/api/ask", json.dumps({"q": "x" * pad, "range": "7d"}, separators=(",", ":")).encode(), json_type)[0]
            self.assertEqual((ask(4096), len(asker.calls)), (200, 1))
            for size in (4097, 20000):
                with self.subTest(size=size):
                    self.assertEqual(ask(size), 400)
            self.assertEqual(len(asker.calls), 1)


@unittest.skipIf(os.name == "nt", "the dispatch engine and its monitor are POSIX-only")
class MonitorPageInBrowser(Served):
    def unavailable(self, why):
        if os.environ.get("AARON_REQUIRE_BROWSER") == "1":
            self.fail(f"AARON_REQUIRE_BROWSER=1 and {why}. Install with: {INSTALL}")
        self.skipTest(f"{why}. Install with: {INSTALL}")

    def test_the_served_page_in_chromium(self):
        if not shutil.which("node"):
            self.unavailable("node is not installed")
        with tempfile.TemporaryDirectory() as tmp:
            late = write_run(Path(tmp), "omega", 1, 20, "claude", "finished", "pass", "Omega task", 1500, None)
            done = subprocess.run(["node", str(SCRIPT), f"http://127.0.0.1:{self.port}/", str(late), str(self.home / "runs" / late.name)],
                                  capture_output=True, text=True, timeout=300)
        if done.returncode == 3:
            self.unavailable(done.stderr.strip())
        self.assertEqual(done.returncode, 0, done.stderr[-1500:])
        results = json.loads(done.stdout)
        self.assertTrue(results, "the browser script reported nothing")
        for result in results:
            with self.subTest(check=result["name"]):
                self.assertTrue(result["ok"], result["detail"])


if __name__ == "__main__":
    unittest.main()
