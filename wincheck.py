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
for state in ("behind","minimized"):
    if state=="minimized": ui.ShowWindow(w._spotify().NativeWindowHandle, 7); time.sleep(3)
    reset(); seen=[]; go=[1]
    def look():
        while go: seen.append(u.GetForegroundWindow()); time.sleep(.01)
    th=threading.Thread(target=look); th.start(); t=time.time()
    try: r=w._play_song("Sweater Weather","The Neighbourhood")
    except Exception as e: r="Error "+repr(e)[:100]; print("\n".join("--- "+l for l in traceback.format_exc().splitlines()), flush=True)
    took=round(time.time()-t,1); time.sleep(1); go.clear(); th.join()
    print("---", state, r, took, "s | title", w._spotify().Name, "| minimized", w._minimized(w._spotify()), "| only his window in front", set(seen)=={note.NativeWindowHandle}, len(seen), flush=True)

I=ui.PatternId
for what,t,act in (("legacy set","want to play",lambda c: c.GetPattern(I.LegacyIAccessiblePattern).SetValue("zz")),("value set","want to play",lambda c: c.GetPattern(I.ValuePattern).SetValue("yy")),("legacy press","by The Neigh",lambda c: c.GetPattern(I.LegacyIAccessiblePattern).DoDefaultAction()),("invoke","by The Neigh",lambda c: c.GetPattern(I.InvokePattern).Invoke())):
    for n in range(3):
        reset(); mn=w._minimized(w._spotify())
        try: r=act(find(t))
        except Exception as e: r=repr(e)[:80]
        time.sleep(.8); print("---", what, n, "minimized", mn, "->", r, "| front", f(), "| title", w._spotify().Name, flush=True)
