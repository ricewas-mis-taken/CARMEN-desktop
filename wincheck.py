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
w=hands_worker.Worker(ui, name, sleep=sleep, run=lambda *a,**k: print("--- HAD TO OPEN IT", a[0][-1], flush=True))
for state in ("behind","minimized"):
    win=w._spotify()
    if state=="minimized": ui.ShowWindow(win.NativeWindowHandle, 7); time.sleep(3)
    front.clear(); t=time.time()
    try: print("---", state, "iconic", w._minimized(win), w._play_song("Sweater Weather","The Neighbourhood"), round(time.time()-t,1), flush=True)
    except Exception as e: print("--- Error", state, repr(e)[:300], flush=True)
    time.sleep(1); print("--- title", w._spotify().Name, "| minimized", w._minimized(w._spotify()), "| in front meanwhile", set(front), ui.GetForegroundControl().Name, flush=True)
    for c,_ in ui.WalkControl(w._spotify()): pass
