import sys, time, subprocess, traceback
sys.path.insert(0, "mac-os")
from mac_os import hands_mac, enforcer_mac
print("--- trusted", enforcer_mac.is_accessibility_trusted(), flush=True)
w = hands_mac.worker()
def do(**j):
    t = time.time()
    try: a = w.do(j)
    except Exception as e: a = {"error": repr(e)[:300]}; (isinstance(e, ValueError) or traceback.print_exc())
    print(f"--- {j} {time.time()-t:.1f}s\n{(a.get('said') or a)}"[:1800], flush=True); return a
def n(a, *words): return next((int(l[1:l.index("]")]) for l in a.get("said", "").splitlines() if l.startswith("[") and all(x in l for x in words)), 1)
open("/tmp/note.txt", "w").write("start")
subprocess.run(["open", "-a", "TextEdit", "/tmp/note.txt"]); subprocess.run(["open", "-a", "Calculator"]); subprocess.run(["open", "-a", "Terminal"]); time.sleep(6)
do(do="look")
a = do(do="look", app="Calculator"); do(do="press", app="Calculator", n=n(a, "7")); do(do="look", app="Calculator", find="7")
a = do(do="look", app="TextEdit"); k = n(a, "edit:"); do(do="about", app="TextEdit", n=k); do(do="type", app="TextEdit", n=k, text="hello {there}"); do(do="look", app="TextEdit")
do(do="key", app="TextEdit", keys="cmd+a"); do(do="key", app="TextEdit", keys="back"); do(do="look", app="TextEdit")
w._ui.SendKeys("typed {{}ok{}} é"); time.sleep(1); do(do="look", app="TextEdit")
do(do="look", app="Terminal"); do(do="key", keys="volume_up"); do(do="close_app", app="Calculator"); do(do="look")
