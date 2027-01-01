import subprocess, time, os, glob, traceback
import hands_worker, uiautomation as ui
open("p.html","w").write("""<title>Spotify Premium</title><input id=q role=combobox aria-label='What do you want to play?'><div id=r></div><script>
let t; q.addEventListener('input',e=>{clearTimeout(t);t=setTimeout(()=>{r.innerHTML='';for(const a of ['Myles Smith','The Neighbourhood']){const b=document.createElement('button');b.setAttribute('aria-label','Play Sweater Weather by '+a);b.textContent='p';b.onclick=()=>{window.n=(window.n||0)+1;document.title=a+' - Sweater Weather '+window.n};r.append(b)}},300)})</script>"""+"<a href=#>x</a>"*300)
edge=glob.glob(r"C:\Program Files*\Microsoft\Edge\Application\msedge.exe")[0]
subprocess.Popen([edge,"--no-first-run","--force-renderer-accessibility","--user-data-dir="+os.path.abspath("prof"),"--app=file:///"+os.path.abspath("p.html").replace("\\","/")]); time.sleep(8)
subprocess.Popen(["notepad.exe"]); time.sleep(3)
ui.Logger.SetLogFile("")
name=lambda pid: "Spotify.exe" if hands_worker._process_name(pid)=="msedge.exe" else hands_worker._process_name(pid)
front=[]
def sleep(s): time.sleep(s); front.append(ui.GetForegroundControl().Name)
w=hands_worker.Worker(ui, name)
import ctypes
u=ctypes.windll.user32
note=next(c for c in ui.GetRootControl().GetChildren() if "Notepad" in c.Name)
def reset():
    u.keybd_event(0x12,0,0,0); u.keybd_event(0x12,0,2,0); ui.SetForegroundWindow(note.NativeWindowHandle); time.sleep(.6)
f=lambda: (ui.GetForegroundControl() or note).Name[:30]
def find(t): return next(m for m,k,n in w._named(w._spotify()) if t in n)()
I=ui.PatternId
def watch(label, act):
    reset(); a=f(); act(); seen=[]
    for _ in range(25): seen.append(f()); time.sleep(.04)
    print("---", label, "| before", a, "| after", list(dict.fromkeys(seen)), flush=True)
w=hands_worker.Worker(ui, name, run=lambda *a,**k: print("--- HAD TO OPEN IT", a[0][-1], flush=True))
import threading
I=ui.PatternId
h=w._spotify().NativeWindowHandle
V=lambda t: find("want to play").GetPattern(I.ValuePattern).SetValue(t)
P=lambda: find("by The Neigh").GetPattern(I.InvokePattern).Invoke()
LV=lambda t: find("want to play").GetPattern(I.LegacyIAccessiblePattern).SetValue(t)
LP=lambda: find("by The Neigh").GetPattern(I.LegacyIAccessiblePattern).DoDefaultAction()
def noact(fn):
    old=u.GetWindowLongW(h,-20); u.SetWindowLongW(h,-20,old|0x08000000)
    try: fn(); time.sleep(.3)
    finally: u.SetWindowLongW(h,-20,old)
def under(fn):
    u.ShowWindow(h,4); u.SetWindowPos(h,1,0,0,0,0,0x13); time.sleep(.3)
    try: fn(); time.sleep(.3)
    finally: u.ShowWindow(h,7)
def watch(label, act):
    u.ShowWindow(h,7); time.sleep(1); reset(); seen=[]; go=[1]; was=w._spotify().Name
    def look():
        while go: seen.append(u.GetForegroundWindow()); time.sleep(.003)
    th=threading.Thread(target=look); th.start(); r="ok"
    try: act()
    except Exception as e: r=repr(e)[:80]
    time.sleep(1); go.clear(); th.join()
    print("---", label, r, "| only his in front", set(seen)=={note.NativeWindowHandle}, "| minimized", bool(u.IsIconic(h)), "| box", find("want to play").GetPattern(I.ValuePattern).Value, "|", was, "->", w._spotify().Name, flush=True)
for n in (1,2):
    watch("noactivate set", lambda: noact(lambda: V("a%d"%n)))
    watch("noactivate press", lambda: noact(P))
    watch("under set", lambda: under(lambda: LV("b%d"%n)))
    watch("under press", lambda: under(LP))
