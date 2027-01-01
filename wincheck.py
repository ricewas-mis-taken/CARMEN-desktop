import sys; sys.stdout.reconfigure(encoding="ascii", errors="backslashreplace")
import subprocess, time, os, ctypes, urllib.request
import hands_worker, uiautomation as ui
req=urllib.request.Request("https://discord.com/api/downloads/distributions/app/installers/latest?channel=stable&platform=win&arch=x64",headers={"User-Agent":"Mozilla/5.0"})
open("DiscordSetup.exe","wb").write(urllib.request.urlopen(req,timeout=120).read()); print("--- got", os.path.getsize("DiscordSetup.exe"))
ad=os.path.expandvars(r"%APPDATA%\discord"); os.makedirs(ad,exist_ok=True); open(ad+r"\settings.json","w").write('{"SKIP_HOST_UPDATE": true}')
subprocess.Popen(["DiscordSetup.exe","-s"])
ui.Logger.SetLogFile(""); u=ctypes.windll.user32
W=hands_worker.Worker(ui, hands_worker._process_name)
def pids(): return [l.split()[1] for l in subprocess.run("tasklist /fi \"imagename eq Discord.exe\" /nh",shell=True,capture_output=True,text=True).stdout.splitlines() if "Discord" in l]
def wins(): return [(w.Name,w.NativeWindowHandle) for w in W._open_windows() if hands_worker._process_name(w.ProcessId).lower().startswith("discord")]
import glob
for i in range(24):
    time.sleep(5)
    if glob.glob(os.path.expandvars(r"%LOCALAPPDATA%\Discord\app-*\Discord.exe")): break
time.sleep(25); subprocess.run("taskkill /f /im Discord.exe & taskkill /f /im DiscordSetup.exe & taskkill /f /im Update.exe",shell=True,capture_output=True); time.sleep(3)
open(ad+r"\settings.json","w").write('{"SKIP_HOST_UPDATE": true}')
subprocess.Popen([glob.glob(os.path.expandvars(r"%LOCALAPPDATA%\Discord\app-*\Discord.exe"))[-1]])
for i in range(16):
    time.sleep(5); n=wins()
    if i%3==0: print("--- wait", i*5, n, len(pids()), flush=True)
    if any(x[0] and "updater" not in x[0].lower() and x[0]!="discord" for x in n): break
time.sleep(12); print("--- windows", wins(), len(pids()))
subprocess.Popen(["notepad.exe"]); time.sleep(3)
N=next(w for w in W._open_windows() if "Notepad" in w.Name).NativeWindowHandle
H=W._discord([]).NativeWindowHandle; start=pids()
if any(n=='MainInstructionIcon' for _m,_k,n in W._named(W._discord([]))): print('---',[n for _m,_k,n in W._named(W._discord([]))][:9]); sys.exit()
def state(tag):
    r=ctypes.c_size_t(); ok=u.SendMessageTimeoutW(H,0,0,0,2,3000,ctypes.byref(r))
    print("---",tag,"answers",bool(ok),"hung",bool(u.IsHungAppWindow(H)),"alive",bool(u.IsWindow(H)),"procs same",pids()==start,flush=True)
state("start")
w=W._discord([]); print("--- seen",[(k,n) for _m,k,n in W._named(w) if n][:40])
for r in range(14):
    u.ShowWindow(N,3); u.ShowWindow(H,7 if r%2 else 4); time.sleep(.6)
    u.keybd_event(0x12,0,0,0); u.keybd_event(0x12,0,2,0); u.SetForegroundWindow(N); time.sleep(.3)
    t=time.time(); note=""
    try:
        w=W._discord([]); W._wake(w)
        f=[(m,k,n) for m,k,n in W._named(w) if k=="Edit"]
        if f:
            c=f[0][0](); note=f[0][2]+" typed "+str(W._type_in(w,c,f[0][2],"hello there friend"))
        W._key("ctrl+k","discord",[]); W._post(H,27)
        for _ in range(20): W._named(w)
    except Exception as e: note="ERR "+repr(e)[:200]
    try: W._rest()
    except Exception as e: note+=" rest "+repr(e)[:100]
    state(f"round {r} {'min' if r%2 else 'cov'} {note} {time.time()-t:.1f}s")
for i in range(3): time.sleep(4); state("after")
