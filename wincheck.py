import sys; sys.stdout.reconfigure(encoding="ascii", errors="backslashreplace")
import subprocess, time, os, glob, traceback, threading, ctypes
import hands_worker, uiautomation as ui
open("p.html","w").write("""<title>T</title><input id=q aria-label='Box'><div id=d contenteditable role=textbox aria-label='Message' style='min-height:30px;border:1px solid'></div>
<button onclick="say('pressed')">Go</button><input type=checkbox aria-label=Tick onchange="say('tick '+this.checked)"><a href='#x' onclick="say('link')">Alink</a><select aria-label=Pick onchange="say('pick '+this.value)"><option>one<option>two</select>
<div role=listitem tabindex=0 aria-label=Row onclick="say('row')">row</div><script>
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

W=hands_worker.Worker(ui, hands_worker._process_name)
u.GetWindowLongW.restype=ctypes.c_long
def find(t): return next(c for c,_ in ui.WalkControl(page, maxDepth=40) if c.Name==t and c.ControlTypeName!="TextControl")
go_=find("Go"); tick=find("Tick")
def press(c):
    try: return bool(c.GetPattern(I.LegacyIAccessiblePattern).DoDefaultAction())
    except Exception as e: return repr(e)[:40]
def trial(label, on, off):
    seen=[]; go=[1]; reset(); time.sleep(1.5); before=press(go_)
    def look():
        while go: seen.append(u.GetForegroundWindow()); time.sleep(.003)
    th=threading.Thread(target=look); th.start(); t=time.time(); out=[]
    try:
        on()
        while time.time()-t<3:
            r=press(tick); out.append(r)
            if r is True: break
            time.sleep(.05)
    except Exception as e: out.append(repr(e)[:80])
    took=round(time.time()-t,2); time.sleep(.3)
    try: off()
    except Exception as e: print("--- off", repr(e)[:80])
    time.sleep(.3); go.clear(); th.join()
    print("---", label, "| before", before, "| after", out[-1], took, "| stolen", any(h!=N for h in seen), "| title", page.Name[:40], flush=True)
from ctypes import wintypes as wt
PROC=ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)
class WC(ctypes.Structure): _fields_=[("style",wt.UINT),("proc",PROC),("a",ctypes.c_int),("b",ctypes.c_int),("inst",wt.HINSTANCE),("icon",wt.HICON),("cur",wt.HANDLE),("bg",wt.HBRUSH),("menu",wt.LPCWSTR),("name",wt.LPCWSTR)]
w2=ctypes.WinDLL("user32"); w2.DefWindowProcW.argtypes=[wt.HWND,wt.UINT,wt.WPARAM,wt.LPARAM]; w2.DefWindowProcW.restype=ctypes.c_ssize_t
w2.CreateWindowExW.argtypes=[wt.DWORD,wt.LPCWSTR,wt.LPCWSTR,wt.DWORD]+[ctypes.c_int]*4+[wt.HWND,wt.HMENU,wt.HINSTANCE,wt.LPVOID]; w2.CreateWindowExW.restype=wt.HWND
keep=[]
def thumb(name):
    p=PROC(lambda h,m,a,b: w2.DefWindowProcW(h,m,a,b)); c=WC(proc=p,name=name); keep.append((p,c)); w2.RegisterClassW(ctypes.byref(c))
    h=w2.CreateWindowExW(0x08000080,name,None,0x80000000,-50,-50,1,1,None,None,None,None); keep.append(h); return h
T={k:thumb(k) for k in ("TaskListThumbnailWnd","MultitaskingViewFrame")}; print("--- made", T)
RECT=wt.RECT()
def sliver(after):
    def on():
        u.GetWindowRect(H,ctypes.byref(RECT)); W_,H_=u.GetSystemMetrics(0),u.GetSystemMetrics(1)
        u.SetWindowPos(H,after,W_-2,H_-2,0,0,0x11)
    def off(): u.SetWindowPos(H,-2,RECT.left,RECT.top,0,0,0x11); u.SetWindowPos(H,1,0,0,0,0,0x13)
    return on,off
for state in ("covered by maximized","minimized under maximized"):
    print("--- ===", state)
    for name,(on,off) in {"nothing":(lambda:None,lambda:None),
        "thumb task": (lambda: u.ShowWindow(T["TaskListThumbnailWnd"],8), lambda: u.ShowWindow(T["TaskListThumbnailWnd"],0)),
        "thumb multi": (lambda: u.ShowWindow(T["MultitaskingViewFrame"],8), lambda: u.ShowWindow(T["MultitaskingViewFrame"],0)),
        "sliver top": sliver(0), "sliver topmost": sliver(wt.HWND(-1))}.items():
        u.ShowWindow(H,9); u.ShowWindow(N,3); reset()
        if state.startswith("min"): u.ShowWindow(H,7); time.sleep(1); W._wake(page)
        trial(name,on,off); W._rest()
