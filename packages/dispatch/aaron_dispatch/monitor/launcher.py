"""The `aaron-ui` command: open the dispatch monitor on this computer.

    aaron-ui                 start it if needed, then open it in the browser
    aaron-ui insights        open one view: live, flow, history or insights
    aaron-ui --no-open       start it if needed and print the address only
    aaron-ui status          say whether it is running
    aaron-ui stop            stop it

The page is served on 127.0.0.1 only. Options are passed on to the server when this command starts
it: --port N, --home DIR, --ask-model NAME, --no-ask.
"""
import argparse
import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request
import webbrowser

HERE = os.path.dirname(os.path.realpath(__file__))
APP = "aaron-dispatch-monitor"
VIEWS = ("live", "flow", "history", "insights")


def ping(port, timeout=1.5):
    """Return the monitor's own answer, None if nothing answers, or False if something else holds the port."""
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/ping", timeout=timeout) as res:
            body = json.loads(res.read().decode("utf-8"))
    except urllib.error.HTTPError:
        return False
    except (urllib.error.URLError, OSError):
        return None
    except ValueError:
        return False
    return body if isinstance(body, dict) and body.get("app") == APP else False


def log_path():
    base = os.environ.get("XDG_STATE_HOME") or os.path.join(os.path.expanduser("~"), ".local", "state")
    folder = os.path.join(base, "aaron-skills", "ui")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, "monitor.log")


def start(args):
    cmd = [sys.executable, os.path.join(HERE, "server.py"), "--port", str(args.port)]
    if args.home:
        cmd += ["--home", args.home]
    if args.ask_model:
        cmd += ["--ask-model", args.ask_model]
    if args.no_ask:
        cmd.append("--no-ask")
    with open(log_path(), "ab") as log:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
    for _ in range(50):
        state = ping(args.port, timeout=0.5)
        if state:
            return state
        if proc.poll() is not None:
            break
        time.sleep(0.1)
    try:
        with open(log_path(), encoding="utf-8", errors="replace") as f:
            tail = f.read()[-400:].strip().splitlines()[-1:]
    except OSError:
        tail = []
    sys.exit("The dashboard did not start." + (" " + tail[0] if tail else "") + f" The log is {log_path()}.")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="aaron-ui", description="Open the dispatch monitor on this computer.")
    ap.add_argument("what", nargs="?", default="open", choices=("open", "status", "stop") + VIEWS)
    ap.add_argument("--port", type=int, default=int(os.environ.get("AARON_UI_PORT") or 4747))
    ap.add_argument("--home", help="dispatch state directory to read")
    ap.add_argument("--ask-model", help="model that answers questions on the Insights view")
    ap.add_argument("--no-ask", action="store_true", help="start with questions off: nothing is sent to a model")
    ap.add_argument("--no-open", action="store_true", help="print the address, do not open a browser")
    args = ap.parse_args(argv)
    url = f"http://127.0.0.1:{args.port}/"
    state = ping(args.port)

    if args.what == "status":
        if state:
            print(f"Running at {url} (process {state.get('pid')}, reading {state.get('home')}, questions {'on' if state.get('ask') else 'off'}).")
            return 0
        print("Not running." if state is None else f"Port {args.port} is used by another program.")
        return 1
    if args.what == "stop":
        if not state:
            print("Not running." if state is None else f"Port {args.port} is used by another program; nothing was stopped.")
            return 0 if state is None else 1
        os.kill(int(state["pid"]), signal.SIGTERM)
        for _ in range(30):
            if ping(args.port, timeout=0.3) is None:
                break
            time.sleep(0.1)
        print("Stopped.")
        return 0

    if state is False:
        sys.exit(f"Port {args.port} is used by another program. Pass --port with a free one.")
    if state is None:
        state = start(args)
        print(f"Started the dashboard (process {state.get('pid')}).")
    elif args.home or args.ask_model or args.no_ask:
        print("Already running, so the options were not applied. Run `aaron-ui stop` first to change them.")
    if args.what in VIEWS:
        url += "?view=" + args.what
    print(url)
    if not args.no_open:
        webbrowser.open(url)
    return 0


if __name__ == "__main__":
    sys.exit(main())
