"""The dispatch monitor: a local page over the engine's run records.

`server.py` reads the records and serves `Monitor.dc.html` on 127.0.0.1; `dc-lite.js` is the small
runtime that draws the page; `launcher.py` is the `aaron-ui` command that starts the server when
needed and opens the page. See docs/dispatch-monitor.md.
"""
