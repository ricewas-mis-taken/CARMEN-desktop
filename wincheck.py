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
def watch(label, act, wait=.8):
    seen=[]; go=[1]; reset()
    def look():
        while go: seen.append(u.GetForegroundWindow()); time.sleep(.003)
    th=threading.Thread(target=look); th.start(); r="ok"
    try: r=act()
    except Exception as e: r=repr(e)[:90]
    time.sleep(wait); go.clear(); th.join()
    other=[cls(h) for h in dict.fromkeys(seen) if h!=N]
    print("---", label, "->", r, "| stolen", other, round(sum(h!=N for h in seen)*1.0/len(seen),2), "| title", page.Name[:60], flush=True)
def find(t,root=None): 
    return next(c for c,_ in ui.WalkControl(root or page, maxDepth=40) if c.Name==t and c.ControlTypeName!="TextControl")
find("Box"); L=lambda t: find(t).GetPattern(I.LegacyIAccessiblePattern)
child=next((c.NativeWindowHandle for c,_ in ui.WalkControl(page,maxDepth=12) if c.ClassName=="Chrome_RenderWidgetHostHWND"),0)
def post(h,vk):
    sc=u.MapVirtualKeyW(vk,0); u.PostMessageW(h,0x100,vk,1|sc<<16)
    if vk==13: pass
    time.sleep(.05); u.PostMessageW(h,0x101,vk,0xC0000001|sc<<16)
def chars(h,t):
    for c in t: u.PostMessageW(h,0x102,ord(c),1); time.sleep(.01)
watch("legacy focus box", lambda: L("Box").Select(1))
watch("legacy set box", lambda: L("Box").SetValue("hello"))
watch("enter to main", lambda: post(H,13)); watch("enter to child", lambda: post(child,13))
watch("legacy focus msg", lambda: L("Message").Select(1))
watch("set msg", lambda: L("Message").SetValue("hey you")); print("--- value", repr(find("Message").GetPattern(I.ValuePattern).Value))
watch("chars msg main", lambda: chars(H,"abc")); print("--- value", repr(find("Message").GetPattern(I.ValuePattern).Value))
watch("chars msg child", lambda: chars(child,"def")); print("--- value", repr(find("Message").GetPattern(I.ValuePattern).Value))
watch("enter msg main", lambda: post(H,13)); watch("enter msg child", lambda: post(child,13))
for t in ("Go","Tick","Alink","Row"): watch("legacy press "+t, lambda: L(t).DoDefaultAction())
watch("legacy set Pick", lambda: L("Pick").SetValue("two"))
watch("pgdn child", lambda: post(child,0x22))
# native
subprocess.Popen(["charmap.exe"]); time.sleep(2); cm=next((c for c in kids() if c.Name=="Character Map"),None)
if cm:
    print("--- charmap", [(c.ControlTypeName,c.Name) for c,_ in ui.WalkControl(cm,maxDepth=4)][:14])
    G=lambda: next(c for c,_ in ui.WalkControl(cm) if c.ControlTypeName=="CheckBoxControl")
    watch("charmap toggle", lambda: G().GetPattern(I.TogglePattern).Toggle())
    watch("charmap legacy", lambda: G().GetPattern(I.LegacyIAccessiblePattern).DoDefaultAction())
    E=lambda: next(c for c,_ in ui.WalkControl(cm) if c.ControlTypeName=="EditControl")
    watch("charmap value set", lambda: E().GetPattern(I.ValuePattern).SetValue("xyz"))
    u.ShowWindow(cm.NativeWindowHandle,7); watch("charmap min toggle", lambda: G().GetPattern(I.TogglePattern).Toggle())
    print("--- min value", E().GetPattern(I.ValuePattern).Value)
# giving the front back
C=cm.NativeWindowHandle if cm else H
def front(h):
    u.keybd_event(0x12,0,0,0); u.keybd_event(0x12,0,2,0); ui.SetForegroundWindow(h); time.sleep(.5)
def back(label, act):
    u.ShowWindow(C,9); reset(); front(C); a=u.GetForegroundWindow()==C; t=time.time(); act(); time.sleep(.4)
    print("--- back", label, "was in front", a, "| his again", u.GetForegroundWindow()==N, cls(u.GetForegroundWindow()), flush=True)
back("SetForegroundWindow", lambda: u.SetForegroundWindow(N))
back("minimize 6", lambda: u.ShowWindow(C,6))
back("minimize 7", lambda: u.ShowWindow(C,7))
back("bottom", lambda: u.SetWindowPos(C,1,0,0,0,0,0x13))
back("switch", lambda: u.SwitchToThisWindow(N,True))
def attach():
    k=ctypes.windll.kernel32; me=k.GetCurrentThreadId(); th=u.GetWindowThreadProcessId(u.GetForegroundWindow(),None); u.AttachThreadInput(me,th,1); u.SetForegroundWindow(N); u.AttachThreadInput(me,th,0)
back("attach", attach)
# starting closed
sh=ctypes.windll.shell32
apps=subprocess.run(["powershell","-NoProfile","-Command","Get-StartApps | % { $_.Name + ' = ' + $_.AppID }"],capture_output=True,text=True).stdout.splitlines(); print("--- apps", len(apps), apps[:40])
def start(how, what): return sh.ShellExecuteW(None,"open",what,None,None,how)
for name in ("Character Map","Paint","Calculator","WordPad","Microsoft Edge","File Explorer","Settings"):
    a=next((x.split(" = ")[1] for x in apps if x.startswith(name+" = ")),None)
    if a: watch("start "+name, lambda: start(7,"shell:AppsFolder\\"+a), 5)
watch("start charmap exe", lambda: start(7,"charmap.exe"),3)
print("--- now", [(c.Name[:30],c.ClassName,bool(u.IsIconic(c.NativeWindowHandle))) for c in kids()])
