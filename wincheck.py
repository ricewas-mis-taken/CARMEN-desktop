import sys; sys.stdout.reconfigure(encoding="ascii", errors="backslashreplace")
import subprocess, time, os, glob, threading, ctypes
import hands_worker, hands, uiautomation as ui
open("d.html","w",encoding="utf-8").write("""<meta charset=utf-8><title>Discord</title><nav>
<div role=treeitem tabindex=0 aria-label="Direct Messages" id=home>DM</div><div role=treeitem tabindex=0 aria-label="School server">S</div>
<div id=srv></div><div id=side><button id=findb>Find or start a conversation</button><ul id=dms></ul></div></nav>
<button>Mute</button><button>Deafen</button><button>User Settings</button><button>Inbox</button><button>Help</button><button>Start Voice Call</button><button>Pinned Messages</button>
<div id=chat></div><div id=modal></div><script>
const S={'The Normal Bois':{t:['rules','hang-out-ideas','general','counting','daily-brief'],v:['Manifest the A+','secret']},'CS Club':{t:['general','help'],v:['Study','Lounge']}};let cur='',warn=0;
function server(n,ch){cur=n;side.style.display='none';srv.innerHTML='';const g=document.createElement('div');g.setAttribute('role','group');g.setAttribute('aria-label',n+' (server)');const ul=document.createElement('ul');ul.setAttribute('aria-label','Channels');
 for(const c of S[n].t){const l=document.createElement('li');const a=document.createElement('a');a.href='#';a.setAttribute('aria-label',(c=='daily-brief'?'unread, ':'')+c+' (text channel)');a.textContent=c;a.onclick=()=>open_(c,'#');l.append(a);ul.append(l)}
 for(const c of S[n].v){const l=document.createElement('li');const a=document.createElement('div');a.setAttribute('role','button');a.tabIndex=0;a.setAttribute('aria-label',c+' (voice channel)'+(c=='secret'?', Private Channel (locked)':''));a.textContent=c;a.onclick=()=>{sent.push('JOINED '+c);ttl()};const o=document.createElement('div');o.setAttribute('role','button');o.tabIndex=-1;o.setAttribute('aria-label','Open Chat');o.textContent='o';o.onclick=()=>open_(c,'#');l.append(a);l.append(o);ul.append(l)}
 g.append(ul);srv.append(g);open_(ch||S[n].t[2]||S[n].t[0],'#')}
function home_(){cur='';srv.innerHTML='';side.style.display=''}
function ttl(){document.title=(cur?'#'+to+' | '+cur:'@'+to)+' - Discord'+(sent.length?' | n'+sent.length+' | '+sent.slice(-3).join(' | '):'')}
const P=['general','aiden','Ion','Mia Chen','ethan_2009','lon wolf'],H=['Marcus','Zoe L'];let to='aiden',sent=[];
function dms(){document.getElementById('dms').innerHTML='';for(const p of P){const l=document.createElement('li');const a=document.createElement('a');a.href='#';a.setAttribute('aria-label',p+' (direct message)');a.textContent=p;a.onclick=()=>open_(p);l.append(a);document.getElementById('dms').append(l)}}
function open_(p,k){if(!k)home_();to=p;const where=(k?cur+' #':'')+p;document.getElementById('modal').innerHTML='';chat.innerHTML='';const e=document.createElement('div');e.contentEditable=true;e.setAttribute('role','textbox');e.setAttribute('aria-label','Message '+(k||'@')+p);e.style='border:1px solid;min-height:30px';
 let model='';const draw=()=>{e.textContent=model||'\\ufeff';const r=document.createRange();r.selectNodeContents(e);r.collapse(false);const s=getSelection();s.removeAllRanges();s.addRange(r)};
 e.addEventListener('beforeinput',ev=>{ev.preventDefault();if(ev.inputType=='insertText'){model+=ev.data;draw()}});
 e.addEventListener('keydown',ev=>{if(ev.key=='Enter'){ev.preventDefault();if(model){const go=()=>{sent.push(where+': '+model);const m=document.createElement('p');m.textContent=model;log.append(m);ttl();model='';draw()};if(model.includes('@everyone')&&!warn){warn=1;const b=document.createElement('button');b.textContent='Send Now';b.onclick=()=>{b.remove();warn=0;go()};chat.append(b)}else if(!model.includes('@everyone'))go()}}});
 const log=document.createElement('div');chat.append(log);draw();chat.append(e);warn=0;ttl()}
function sw(){const m=document.getElementById('modal');m.innerHTML='<div role=dialog aria-label="Quick Switcher"><input id=q role=combobox aria-label="Quick switcher" placeholder="Where would you like to go?"><div role=listbox id=o></div></div>';
 const q=document.getElementById('q'),o=document.getElementById('o');const show=()=>setTimeout(()=>{o.innerHTML='';const star=q.value[0]=='*',hash=q.value[0]=='#',w=q.value.toLowerCase().replace(/^[@#*]/,'');const L=star?Object.keys(S):hash?(cur?S[cur].t:[]):P.concat(H);for(const p of L.filter(x=>x.toLowerCase().includes(w)).slice(0,5)){const d=document.createElement('div');d.setAttribute('role','option');d.setAttribute('aria-label',p+', Direct Message');d.textContent=p;d.onclick=()=>{m.innerHTML='';star?server(p):open_(p,hash?'#':'')};o.append(d)}},250);
 q.oninput=show;q.onkeydown=e=>{if(e.key=='Enter'&&o.firstChild)o.firstChild.click();if(e.key=='Escape')m.innerHTML=''};q.focus();show()}
document.getElementById('findb').onclick=sw;document.addEventListener('keydown',e=>{if(e.ctrlKey&&e.key=='k'){e.preventDefault();sw()}});
home.onclick=()=>home_();if(location.hash=='#nofind')document.getElementById('findb').remove();dms();open_('aiden')</script>""")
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
def send(to, text, state, **kw):
    u.ShowWindow(N,3); H=D().NativeWindowHandle
    u.ShowWindow(H, 7 if state=="minimized" else 4); time.sleep(1); reset(); seen=[]; go=[1]
    def look():
        while go: seen.append((time.time(),u.GetForegroundWindow())); time.sleep(.003)
    th=threading.Thread(target=look); th.start(); t=time.time(); asked=[]; step.clear()
    try: r=hands._message({"to":to,"text":text,**kw}, [], lambda q: asked.append(q) or True, W.do)
    except Exception as e: r="ERROR "+repr(e)[:260]
    took=time.time()-t
    try: W._rest()
    except Exception as e: print("--- rest", e)
    time.sleep(.5); go.clear(); th.join()
    gone=sum(h!=N for _,h in seen)/len(seen)*(seen[-1][0]-seen[0][0])
    b=W._wait_for(W._whole(D()), W._field(hands_worker._COMPOSER), .5); print("--- left in box", b and b[1], repr(W._written(b[0](), b[1])) if b else None) if "ERROR" in r else 0
    print("---", state, to, "->", r, "|", round(took,1), "s | keyboard gone", round(gone,2), "| lost in", step[:], "| asked", asked, "| title", D().Name[:170], flush=True)
NB="The Normal Bois"
for st in ("minimized","covered","minimized"):
    send("Ion","yo im running late", st)
    send("general","@everyone anyone wanna call?", st)
    send("general","@everyone anyone wanna call?", st, server="normal boys")
    send("voice","@everyone anyone wanna call "+st, st, server=NB, voice=True)
    send("general","hey cs", st, server="CS Club")
    send("counting","42", st, server=NB)
    send("nope","hi", st, server=NB)
    send("x","hi", st, server="Chess Team")
    send("Aidan","its me lol", st)
# a draft of his own
b=W._wait_for(W._whole(D()), W._field(hands_worker._COMPOSER), 2); print("--- box", b and b[1])
for l in open("private/discord_seen.txt",encoding="utf-8").read().splitlines()[:25] if os.path.exists("private/discord_seen.txt") else []: print("--- seen", l)
