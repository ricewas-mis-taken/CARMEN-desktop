import json, subprocess, sys, time, tkinter, os
p = subprocess.Popen([sys.executable, "hands_worker.py"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding="utf-8")
def do(**j):
    t = time.time(); p.stdin.write(json.dumps(j) + "\n"); p.stdin.flush(); a = json.loads(p.stdout.readline())
    print(f"--- {j} {time.time()-t:.1f}s\n{(a.get('said') or a)}"[:2500], flush=True); return a
subprocess.Popen(["charmap.exe"]); subprocess.Popen(["notepad.exe"]); subprocess.Popen(["powershell.exe"], creationflags=16); time.sleep(6)
do(do="look"); do(do="look", app="charmap"); a = do(do="look", app="notepad")
n = next((int(l[1:l.index("]")]) for l in a.get("said", "").splitlines() if l.startswith("[") and ("document" in l or "edit:" in l)), 1)
do(do="about", app="notepad", n=n); do(do="type", app="notepad", n=n, text="hello {there}", enter=True); do(do="key", app="notepad", keys="ctrl+a"); do(do="look", app="notepad")
a = do(do="look", app="charmap"); n = next((int(l[1:l.index("]")]) for l in a.get("said", "").splitlines() if "checkbox" in l), 1)
do(do="press", app="charmap", n=n); do(do="look", app="charmap", find="advanced")
do(do="look", app="powershell"); do(do="open_app", app="Windows PowerShell"); do(do="open_app", app="Paint"); do(do="open_app", app="nonsense"); do(do="look")
do(do="key", keys="volume_up"); do(do="close_app", app="charmap"); do(do="look")
p.stdin.close(); print("exit", p.wait(5))
