import sys; sys.stdout.reconfigure(encoding="ascii", errors="backslashreplace")
import subprocess, time, os, glob, traceback, threading, ctypes
import hands_worker, uiautomation as ui
open("p.html","w").write("""<title>T</title><input id=q aria-label='Box'><div id=d contenteditable role=textbox aria-label='Message' style='min-height:30px;border:1px solid'></div>
<button onclick="say('pressed')">Go</button><input type=checkbox aria-label=Tick onchange="say('tick '+this.checked)"><a href='#x' onclick="say('link')">Alink</a><select aria-label=Pick onchange="say('pick '+this.value)"><option>one<option>two</select>
<input id=s aria-label="What do you want to play?"><div id=r></div><div role=listitem tabindex=0 aria-label=Row onclick="say('row')">row</div><script>
s.addEventListener('input',()=>setTimeout(()=>{r.innerHTML='';for(const a of ['Myles Smith','The Neighbourhood']){const b=document.createElement('button');b.setAttribute('aria-label','Play Sweater Weather by '+a);b.onclick=()=>say(a+' plays');r.append(b)}},300));
function say(t){document.title='T '+t}
q.onfocus=()=>say('focus box');d.onfocus=()=>say('focus msg');
q.onkeydown=e=>{if(e.key=='Enter')say('enter box '+q.value)};
d.onkeydown=e=>{if(e.key=='Enter'){e.preventDefault();say('sent '+d.innerText);d.innerText=''}};
document.addEventListener('keydown',e=>{if(e.ctrlKey&&e.key=='k')say('ctrl k');if(e.key=='PageDown')say('pgdn')})</script>""")
edge=glob.glob(r"C:\Program Files*\Microsoft\Edge\Application\msedge.exe")[0]
subprocess.Popen([edge,"--no-first-run","--force-renderer-accessibility","--user-data-dir="+os.path.abspath("prof"),"--app=file:///"+os.path.abspath("p.html").replace("\\","/")]); time.sleep(8)
subprocess.Popen(["notepad.exe"]); time.sleep(3)
ui.Logger.SetLogFile("")
u=ctypes.windll.user32; I=ui.PatternId
kids=lambda: ui.GetRootControl().GetChildren()
note=next(c for c in kids() if "Notepad" in c.Name); N=note.NativeWindowHandle
page=next(c for c in kids() if c.Name.startswith("T") and c.ClassName=="Chrome_WidgetWin_1"); H=page.NativeWindowHandle
print("--- classes", note.ClassName, page.ClassName, flush=True)
def reset():
    u.keybd_event(0x12,0,0,0); u.keybd_event(0x12,0,2,0); ui.SetForegroundWindow(N); time.sleep(.6)
def cls(h):
    b=ctypes.create_unicode_buffer(80); u.GetClassNameW(h,b,80); return b.value
import re
W=hands_worker.Worker(ui, hands_worker._process_name)
def title(): return page.Name[:70]
def job(label, **j):
    seen=[]; go=[1]; reset()
    def look():
        while go: seen.append((time.time(),u.GetForegroundWindow())); time.sleep(.003)
    th=threading.Thread(target=look); th.start(); t=time.time()
    try: r=W.do(j)["said"]
    except Exception as e: r="ERROR "+repr(e)[:120]
    took=time.time()-t; time.sleep(.8); go.clear(); th.join()
    gone=sum(h!=N for _,h in seen)/len(seen)*(seen[-1][0]-seen[0][0])
    print("---", label, "->", r.replace("\n"," / ")[:110], "|", round(took,1), "s | keyboard gone", round(gone,2), "s", sorted({cls(h) for _,h in seen if h!=N}), "| his again", u.GetForegroundWindow()==N, "| title", title(), flush=True)
    return r
def n(listing, name): return int(re.search(r"\[(\d+)\] [a-z]+: "+name, listing)[1])
open("hung.py","w").write("import ctypes,time\nctypes.windll.user32.CreateWindowExW.restype=ctypes.c_void_p\nh=ctypes.windll.user32.CreateWindowExW(0,'STATIC','Hung Thing',0x10CF0000,50,50,300,200,None,None,None,None)\ntime.sleep(900)")
subprocess.Popen([sys.executable,"hung.py"]); time.sleep(8)
def old():
    t=time.time(); names=[(c.Name,c.ControlTypeName) for c in ui.GetRootControl().GetChildren()]; return round(time.time()-t,2), len(names)
if "nothing"=="": pass
t=time.time(); got=W.do({"do":"look"})["said"]; print("--- list with a frozen program open", round(time.time()-t,3), "s", got.replace("\n"," / ")[:400], flush=True)
r=[]; th=threading.Thread(target=lambda: r.append(old()), daemon=True); th.start(); th.join(60); print("--- the old way", r or "more than 60 s", flush=True)
for state in ("plain","covered","minimized and covered"):
    print("--- ===", state, flush=True)
    if state=="covered": u.ShowWindow(N,3); time.sleep(1)
    if state.startswith("min"): u.ShowWindow(H,7); time.sleep(1)
    l=job("look",do="look",app="msedge")
    try:
        job("type box",do="type",app="msedge",n=n(l,"Box"),text="hello "+state,enter=True)
        job("type message",do="type",app="msedge",n=n(l,"Message"),text="yo "+state+" \U0001f600",enter=True)
        for t in ("Go","Tick","Alink"): job("press "+t,do="press",app="msedge",n=n(l,t))
        job("pagedown",do="key",app="msedge",keys="pagedown"); job("ctrl+k",do="key",app="msedge",keys="ctrl+k")
    except Exception as e: print("--- ERROR", repr(e)[:200], l[:600].replace("\n"," / "))
    print("--- minimized before rest", bool(u.IsIconic(H))); job("rest",do="rest"); print("--- after", bool(u.IsIconic(H)), flush=True)
S=hands_worker.Worker(ui, lambda pid: "Spotify.exe" if hands_worker._process_name(pid)=="msedge.exe" else hands_worker._process_name(pid), run=lambda *a,**k: print("--- HAD TO OPEN IT"))
keepW=W
W=S
u.ShowWindow(H,4); reset()
for how in ("covered","minimized and covered"):
    if how[0]=="m": u.ShowWindow(H,7); time.sleep(1)
    job("song "+how,do="play_song",title="Sweater Weather",artist="The Neighbourhood"); print("--- minimized", bool(u.IsIconic(H)))
W=keepW
job("open charmap",do="open_app",app="Character Map")
job("open charmap again",do="open_app",app="charmap")
l=job("look charmap",do="look",app="charmap"); print("--- ", l[:300].replace("\n"," / "))
try:
    job("charmap type",do="type",app="charmap",n=n(l,"Characters"),text="xyz"); job("charmap tick",do="press",app="charmap",n=n(l,"Advanced"))
    print("--- ", W.do(dict(do="look",app="charmap"))["said"][-300:].replace("\n"," / "))
except Exception as e: print("--- ERROR", repr(e)[:200])
job("rest",do="rest"); job("close charmap",do="close_app",app="charmap")
for a in ("Paint","Calculator","Settings","File Explorer"): job("open "+a,do="open_app",app=a)
l=job("look calc",do="look",app="calc")
try:
    for k in ("7","Add","5","Equals"): job("calc "+k,do="press",app="calc",n=n(l,k))
    print("--- ", W.do(dict(do="look",app="calc"))["said"][:200].replace("\n"," / "))
except Exception as e: print("--- ERROR", repr(e)[:200], l[:400].replace("\n"," / "))
job("rest",do="rest")
job("show calc",do="open_app",app="Calculator",show=True)
print("--- windows", [(c.Name[:30],c.ClassName,bool(u.IsIconic(c.NativeWindowHandle))) for c in kids()])
