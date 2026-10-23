#!/usr/bin/env python3
"""Self-test: validate WS+CDP plumbing against a throwaway Edge instance.
Launched by selftest.sh on port 9223 with a temp profile + data: page.
Does NOT touch your real Edge or login."""
import os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from cdp import find_target, connect, version_info

PORT = 9223


def ok(s): print("  [ok]  " + s)
def fail(s): print("  [FAIL] " + s)


print("selftest: WS+CDP against throwaway Edge on port", PORT)
try:
    v = version_info(PORT)
except Exception as e:
    fail("cannot reach debug port: " + str(e)); sys.exit(1)
ok("version_info: " + v.get("Browser", "?"))

t = find_target(PORT, lambda t: True)
if not t:
    fail("no page target"); sys.exit(1)
ok("page target: " + (t.get("url") or "")[:50])

cdp = connect(t["webSocketDebuggerUrl"])
cdp.call("Runtime.enable")

r = cdp.call("Runtime.evaluate", {"expression":
           "(()=>{window.__t=6*7; return window.__t;})()", "returnByValue": True})
val = r and r.get("result", {}).get("value")
if val == 42:
    ok("Runtime.evaluate 6*7 = 42")
else:
    fail("evaluate returned: " + str(r)); sys.exit(1)

# trusted-click test: a real CDP click must set isTrusted=true
cdp.call("Runtime.evaluate", {"expression":
         "(()=>{window.__ct=null;document.addEventListener('click',e=>{window.__ct=e.isTrusted;},{once:true});return 'ready';})()",
         "returnByValue": True})
cdp.call("Input.dispatchMouseEvent", {"type": "mouseMoved", "x": 50, "y": 50})
time.sleep(0.1)
cdp.call("Input.dispatchMouseEvent", {"type": "mousePressed", "x": 50, "y": 50,
         "button": "left", "buttons": 1, "clickCount": 1})
time.sleep(0.06)
cdp.call("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": 50, "y": 50,
         "button": "left", "buttons": 0, "clickCount": 1})
time.sleep(0.3)
r = cdp.call("Runtime.evaluate", {"expression": "window.__ct", "returnByValue": True})
ct = r and r.get("result", {}).get("value")
if ct is True:
    ok("trusted click: isTrusted=true  (CDP input is indistinguishable from real mouse)")
else:
    fail("isTrusted = " + str(ct))

# cleanly close ONLY this throwaway browser instance
try:
    bws = version_info(PORT)["webSocketDebuggerUrl"]
    bcdp = connect(bws)
    bcdp.call("Browser.close")
    ok("closed throwaway Edge instance")
except Exception as e:
    print("  (cleanup skipped: " + str(e) + ")")

print("SELFTEST PASS" if ct is True else "SELFTEST FAIL")
sys.exit(0 if ct is True else 1)
