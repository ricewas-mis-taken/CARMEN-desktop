import subprocess, time, os, glob, traceback
import hands_worker, uiautomation as ui
open("p.html","w").write("""<title>Spotify Premium</title><input id=q role=combobox aria-label='What do you want to play?'><div id=r></div><script>
let t; q.addEventListener('input',e=>{clearTimeout(t);t=setTimeout(()=>{r.innerHTML='';for(const a of ['Myles Smith','The Neighbourhood']){const b=document.createElement('button');b.setAttribute('aria-label','Play Sweater Weather by '+a);b.textContent='p';b.onclick=()=>document.title=a+' - Sweater Weather';r.append(b)}},300)})</script>"""+"<a href=#>x</a>"*300)
edge=glob.glob(r"C:\Program Files*\Microsoft\Edge\Application\msedge.exe")[0]
subprocess.Popen([edge,"--no-first-run","--force-renderer-accessibility","--user-data-dir="+os.path.abspath("prof"),"--app=file:///"+os.path.abspath("p.html").replace("\\","/")]); time.sleep(8)
subprocess.Popen(["notepad.exe"]); time.sleep(3)
ui.Logger.SetLogFile("")
name=lambda pid: "Spotify.exe" if hands_worker._process_name(pid)=="msedge.exe" else hands_worker._process_name(pid)
front=[]
def sleep(s): time.sleep(s); front.append(ui.GetForegroundControl().Name)
w=hands_worker.Worker(ui, name, sleep=sleep)
def show(t):
    print("---", t, [(k,n) for m,k,n in w._named(w._spotify()) if k in ("Edit","ComboBox","Button","Document")][:14], flush=True)
show("start")
def box(): return next(m for m,k,n in w._named(w._spotify()) if "want to play" in n)()
b=box(); v=b.GetPattern(ui.PatternId.ValuePattern); print("--- pattern", bool(v), v and v.IsReadOnly, v and v.Value, flush=True)
print("--- set", v.SetValue("abc")); time.sleep(1.5); print("--- value", v.Value); show("after set")
l=b.GetPattern(ui.PatternId.LegacyIAccessiblePattern); 
try: print("--- legacy", l.SetValue("legacy")); time.sleep(1.5); print("--- value", v.Value); show("after legacy")
except Exception as e: print("--- Error", repr(e)[:150])
h=next((c for c,_ in ui.WalkControl(w._spotify(), maxDepth=12) if c.ClassName=="Chrome_RenderWidgetHostHWND"), None); print("--- render", h and h.NativeWindowHandle)
import ctypes
b.SetFocus(); time.sleep(.5); print("--- front after focus", ui.GetForegroundControl().Name)
if h:
    for c in "Sweater": ctypes.windll.user32.PostMessageW(h.NativeWindowHandle, 0x0102, ord(c), 1); time.sleep(.03)
    time.sleep(1.5); print("--- value", v.Value, "front", ui.GetForegroundControl().Name); show("after posted keys")
