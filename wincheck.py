import subprocess, time, os, glob, traceback
import facts, music, hands_worker, uiautomation as ui
for q in ("what's the weather like tomorrow","will it be snowing in Brianhead?","is it raining in New York right now"):
    t=time.time(); print("---", q, "|", facts.look_up(q)[:230], round(time.time()-t,2), flush=True)
rows="".join(f"<div role=row aria-label='Song {i} by X'><button aria-label='Play Song {i} by X'>p</button><a href=#>Song {i}</a></div>" for i in range(150))
open("p.html","w").write("<title>Spotify Premium</title><div id=o>-</div><button aria-label='Play Sweater Weather by Myles Smith' onclick=\"o.innerText='WRONG'\">p</button><button aria-label='Play Sweater Weather by The Neighbourhood' onclick=\"document.title='The Neighbourhood - Sweater Weather'\">p</button>"+rows)
edge=glob.glob(r"C:\Program Files*\Microsoft\Edge\Application\msedge.exe")[0]
page="file:///"+os.path.abspath("p.html").replace("\\","/")
subprocess.Popen(["notepad.exe"]); time.sleep(3)
ui.Logger.SetLogFile("")
def run(cmd, **k):
    print("--- run", cmd[-1], flush=True)
    subprocess.Popen([edge,"--no-first-run","--force-renderer-accessibility","--user-data-dir="+os.path.abspath("prof"),"--app="+page])
w=hands_worker.Worker(ui, lambda pid: "Spotify.exe" if hands_worker._process_name(pid)=="msedge.exe" else hands_worker._process_name(pid), run=run)
print("--- find", music.find("sweater weather"), list(music.codes.items())[:1], flush=True)
t=time.time()
try: print("--- did", w._play_song("Sweater Weather","The Neighbourhood","USSM11300080"), round(time.time()-t,1), flush=True)
except Exception as e: print("--- Error", repr(e)[:300], flush=True); traceback.print_exc()
time.sleep(1); print("--- front", ui.GetForegroundControl().Name, "| windows", [c.Name for c in ui.GetRootControl().GetChildren() if c.Name][:6])
win=next(x for x,_t,a,_n in w._windows([]) if a=="Spotify.exe"); t=time.time(); n=w._named(win); print("--- named", len(n), round(time.time()-t,2)); t=time.time(); k=sum(1 for _ in ui.WalkControl(win,maxDepth=40)); print("--- walked", k, round(time.time()-t,2))
