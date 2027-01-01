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
find("want to play"); watch("named only", lambda: w._named(w._spotify()))
watch("value.SetValue", lambda: find("want to play").GetPattern(I.ValuePattern).SetValue("a"))
watch("legacy.SetValue", lambda: find("want to play").GetPattern(I.LegacyIAccessiblePattern).SetValue("b"))
time.sleep(1)
watch("invoke", lambda: find("by The Neigh").GetPattern(I.InvokePattern).Invoke())
watch("legacy default", lambda: find("by The Neigh").GetPattern(I.LegacyIAccessiblePattern).DoDefaultAction())
def noact(fn):
    h=w._spotify().NativeWindowHandle; old=u.GetWindowLongW(h,-20); u.SetWindowLongW(h,-20,old|0x08000000)
    try: fn(); time.sleep(.3)
    finally: u.SetWindowLongW(h,-20,old)
watch("noactivate + SetValue", lambda: noact(lambda: find("want to play").GetPattern(I.ValuePattern).SetValue("c")))
time.sleep(1)
watch("noactivate + invoke", lambda: noact(lambda: find("by The Neigh").GetPattern(I.InvokePattern).Invoke()))
def dis(fn):
    h=w._spotify().NativeWindowHandle; u.EnableWindow(h,0)
    try: fn(); time.sleep(.3)
    finally: u.EnableWindow(h,1)
watch("disabled + SetValue", lambda: dis(lambda: find("want to play").GetPattern(I.ValuePattern).SetValue("d"))); time.sleep(1)
watch("disabled + invoke", lambda: dis(lambda: find("by The Neigh").GetPattern(I.InvokePattern).Invoke()))
time.sleep(.5); print("--- title", w._spotify().Name, "value", find("want to play").GetPattern(I.ValuePattern).Value)
