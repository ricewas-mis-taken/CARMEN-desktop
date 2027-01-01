import sys; sys.stdout.reconfigure(encoding="ascii", errors="backslashreplace")
import subprocess, time, os, glob, ctypes, json
import hands_worker, uiautomation as ui, commands
open("f.html","w").write("""<title>F</title><body style='height:5000px;margin:0'><button id=s onclick="t('saved')">Save draft</button> <button onclick="t('dup')">Copy</button><button onclick="t('dup')">Copy</button> <button onclick="t('SENT')">Send</button>
<p id=p>hello selected world</p><input id=i aria-label=Name><button id=st onclick="this.remove()">Stop response</button><canvas id=c width=200 height=100 style='background:#ccc;position:fixed;left:300px;top:200px' onclick="t('canvas '+event.offsetX+' '+event.offsetY)"></canvas>
<script>function t(x){document.title='F '+x} onscroll=()=>t('y'+Math.round(scrollY));
onkeydown=e=>{if(e.ctrlKey&&e.key=='c')t('copied')}; function pick(){const r=document.createRange();r.selectNodeContents(p);getSelection().removeAllRanges();getSelection().addRange(r)}</script>""")
edge=glob.glob(r"C:\Program Files*\Microsoft\Edge\Application\msedge.exe")[0]
subprocess.Popen([edge,"--no-first-run","--force-renderer-accessibility","--user-data-dir="+os.path.abspath("p3"),"--app=file:///"+os.path.abspath("f.html").replace("\\","/")]); time.sleep(8)
ui.Logger.SetLogFile(""); u=ctypes.windll.user32
W=hands_worker.Worker(ui, hands_worker._process_name)
page=next(w for w in W._open_windows() if w.Name.startswith("F")); H=page.NativeWindowHandle
def front(h): u.keybd_event(0x12,0,0,0); u.keybd_event(0x12,0,2,0); u.SetForegroundWindow(h); time.sleep(.5)
title=lambda: next((w.Name for w in W._open_windows() if w.NativeWindowHandle==H),"gone")
def go(said=None, **job):
    job=job or commands.parse(said); t=time.time()
    try: r=W.do({**job,"blocked":job.get("blocked",[])})
    except Exception as e: r="ERROR "+repr(e)[:170]
    took=round(time.time()-t,2); time.sleep(.5); print("---", said or job["do"], job, "->", r, took, "s | title", title(), flush=True); return r
front(H)
go("scroll down"); go("scroll up a lot"); go("click the Save draft button"); go("click copy"); go("click Send"); go("where is the save draft button")
b=next(m for m,k,n in W._named(W._whole(page)) if n=="Name")(); b.SetFocus(); go("type hey there {x}"); print("--- typed", b.GetPattern(ui.PatternId.ValuePattern).Value)
go("busy", do="busy", app="msedge"); W._press(W._whole(page), next(m for m,k,n in W._named(W._whole(page)) if n=="Stop response")()); time.sleep(.4); go("busy", do="busy", app="msedge")
r=W._rect(next(m for m,k,n in W._named(W._whole(page)) if n=="Save draft")()); print("--- rect", r)
# select text, by double click on the paragraph
para=next(c for c,_ in ui.WalkControl(W._whole(page)) if "selected world" in (c.Name or "")); q=para.BoundingRectangle
go("dbl", do="click_at", x=q.left+60, y=(q.top+q.bottom)//2, how="double"); go("selected", do="selected"); go("copy that")
box=(ctypes.c_long*4)(); u.GetWindowRect(H,box); cur=(ctypes.c_long*2)(); u.SetCursorPos(5,5)
go("at canvas", do="at", x=r[0]+340, y=r[1]+240); go("click canvas", do="click_at", x=r[0]+340, y=r[1]+240); u.GetCursorPos(cur); print("--- mouse back", list(cur))
print("--- screens", W._screens())
for w in ("left","right","center","maximize","left","minimize","restore","other"):
    go("arrange "+w, do="arrange", app="msedge", where=w); u.GetWindowRect(H,box); print("---   at", list(box), "min", bool(u.IsIconic(H)), "max", bool(u.IsZoomed(H)))
subprocess.Popen(["powershell","-NoExit"], creationflags=16); time.sleep(4)
ps=next((w for w in W._open_windows() if "owershell" in W._process(w.ProcessId).lower() or "owerShell" in w.Name or "onhost" in W._process(w.ProcessId)),None); print("--- ps", ps and ps.Name)
if ps: front(ps.NativeWindowHandle); go("paste"); go("type rm"); go("press enter")
go("click nonsense thing", do="arrange", app="hoofball", where="left")
