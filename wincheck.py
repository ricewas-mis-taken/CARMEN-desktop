import sys; sys.stdout.reconfigure(encoding="ascii", errors="backslashreplace")
import subprocess, time, os, glob, threading, ctypes
import hands_worker, hands, uiautomation as ui
open("d.html","w",encoding="utf-8").write("""<meta charset=utf-8><title>Discord</title><nav>
<div role=treeitem tabindex=0 aria-label="Direct Messages" id=home>DM</div><div role=treeitem tabindex=0 aria-label="School server">S</div>
<div id=side><button id=find>Find or start a conversation</button><ul id=dms></ul></div></nav>
<button>Mute</button><button>Deafen</button><button>User Settings</button><button>Inbox</button><button>Help</button><button>Start Voice Call</button><button>Pinned Messages</button>
<div id=chat></div><div id=modal></div><script>
const P=['aiden','Ion','Mia Chen','ethan_2009','lon wolf'],H=['Marcus','Zoe L'];let to='aiden',sent=[];
function dms(){document.getElementById('dms').innerHTML='';for(const p of P){const l=document.createElement('li');const a=document.createElement('a');a.href='#';a.setAttribute('aria-label',p+' (direct message)');a.textContent=p;a.onclick=()=>open_(p);l.append(a);document.getElementById('dms').append(l)}}
function open_(p){to=p;document.getElementById('modal').innerHTML='';chat.innerHTML='';const e=document.createElement('div');e.contentEditable=true;e.setAttribute('role','textbox');e.setAttribute('aria-label','Message @'+p);e.style='border:1px solid;min-height:30px';
 let model='';const draw=()=>{e.textContent=model||'\\ufeff';const r=document.createRange();r.selectNodeContents(e);r.collapse(false);const s=getSelection();s.removeAllRanges();s.addRange(r)};
 e.addEventListener('beforeinput',ev=>{ev.preventDefault();if(ev.inputType=='insertText'){model+=ev.data;draw()}});
 e.addEventListener('keydown',ev=>{if(ev.key=='Enter'){ev.preventDefault();if(model){sent.push(to+': '+model);document.title='@'+to+' - Discord | '+sent.join(' | ');model='';draw()}}});
 draw();chat.append(e);document.title='@'+p+' - Discord'+(sent.length?' | '+sent.join(' | '):'')}
function sw(){const m=document.getElementById('modal');m.innerHTML='<div role=dialog aria-label="Quick Switcher"><input id=q role=combobox aria-label="Quick switcher" placeholder="Where would you like to go?"><div role=listbox id=o></div></div>';
 const q=document.getElementById('q'),o=document.getElementById('o');const show=()=>setTimeout(()=>{o.innerHTML='';for(const p of P.concat(H).filter(x=>x.toLowerCase().includes(q.value.toLowerCase().replace('@',''))).slice(0,5)){const d=document.createElement('div');d.setAttribute('role','option');d.setAttribute('aria-label',p+', Direct Message');d.textContent=p;d.onclick=()=>open_(p);o.append(d)}},250);
 q.oninput=show;q.onkeydown=e=>{if(e.key=='Enter'&&o.firstChild)o.firstChild.click();if(e.key=='Escape')m.innerHTML=''};q.focus();show()}
find.onclick=sw;document.addEventListener('keydown',e=>{if(e.ctrlKey&&e.key=='k'){e.preventDefault();sw()}});
home.onclick=()=>{side.style.display=''};if(location.hash=='#nofind')find.remove();dms();open_('aiden')</script>""")
edge=glob.glob(r"C:\Program Files*\Microsoft\Edge\Application\msedge.exe")[0]
subprocess.Popen([edge,"--no-first-run","--force-renderer-accessibility","--user-data-dir="+os.path.abspath("prof2"),"--app=file:///"+os.path.abspath("d.html").replace("\\","/")+(sys.argv[1] if len(sys.argv)>1 else "")]); time.sleep(8)
subprocess.Popen(["notepad.exe"]); time.sleep(3)
ui.Logger.SetLogFile(""); u=ctypes.windll.user32
W=hands_worker.Worker(ui, lambda pid: "Discord.exe" if hands_worker._process_name(pid)=="msedge.exe" else hands_worker._process_name(pid))
note=next(w for w in W._open_windows() if "Notepad" in w.Name); N=note.NativeWindowHandle
D=lambda: next(w for w in W._open_windows() if "Discord" in w.Name and "Notepad" not in w.Name)
def reset():
    u.keybd_event(0x12,0,0,0); u.keybd_event(0x12,0,2,0); u.SetForegroundWindow(N); time.sleep(.6)
step=[]
for nm in ("_press","_type_unseen","_post","_key","_search_chat"):
    def wrap(f=getattr(W,nm),nm=nm):
        def g(*a,**k):
            r=f(*a,**k)
            if u.GetForegroundWindow()!=N and len(step)<6: step.append(nm)
            return r
        return g
    setattr(W,nm,wrap())
def send(to, text, state):
    u.ShowWindow(N,3); H=D().NativeWindowHandle
    u.ShowWindow(H, 7 if state=="minimized" else 4); time.sleep(1); reset(); seen=[]; go=[1]
    def look():
        while go: seen.append((time.time(),u.GetForegroundWindow())); time.sleep(.003)
    th=threading.Thread(target=look); th.start(); t=time.time(); asked=[]; step.clear()
    try: r=hands._message({"to":to,"text":text}, [], lambda q: asked.append(q) or True, W.do)
    except Exception as e: r="ERROR "+repr(e)[:260]
    took=time.time()-t
    try: W._rest()
    except Exception as e: print("--- rest", e)
    time.sleep(.5); go.clear(); th.join()
    gone=sum(h!=N for _,h in seen)/len(seen)*(seen[-1][0]-seen[0][0])
    b=W._wait_for(W._whole(D()), W._field(hands_worker._COMPOSER), .5); print("--- left in box", b and b[1], repr(W._written(b[0](), b[1])) if b else None) if "ERROR" in r else 0
    print("---", state, to, "->", r, "|", round(took,1), "s | keyboard gone", round(gone,2), "| lost in", step[:], "| asked", asked, "| title", D().Name[:170], flush=True)
u.ShowWindow(N,3); reset(); win=W._whole(D()); W._wake(win)
f=W._field(hands_worker._SWITCHER)
def snap(l): print("---", l, round(time.time()-T,2), [(k,n) for m,k,n in W._named(win) if k in ("ComboBox","Edit","ListItem","Document") and n][:9], "| last err", flush=True)
T=time.time(); btn=next(m for m,k,n in W._named(win) if n.startswith("Find or")); b=btn(); old=b.GetPattern(ui.PatternId.LegacyIAccessiblePattern)
print("--- btn", b.ControlTypeName, old and old.DefaultAction); print("--- pressed", old.DoDefaultAction(waitTime=0.05))
for _ in range(6): snap("after find"); time.sleep(.4)
box=f(W._named(win)); print("--- box", box and box[1])
if not box: W._key("ctrl+k","discord",[]); time.sleep(.5); snap("after ctrl k"); box=f(W._named(win))
c=box[0](); V=lambda: repr(c.GetPattern(ui.PatternId.ValuePattern).Value)
print("--- value", V(), "focus"); W._cursor_in(c); W._letters_to(win,"@Mar")
for _ in range(5): print("--- typed", V()); time.sleep(.3)
snap("typed"); c=f(W._named(win))[0](); print("--- fresh control", V())
