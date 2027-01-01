import subprocess, sys, time, wave, struct, math, os, glob, traceback
import dim
dim.prepare(); import importlib; importlib.invalidate_caches()
w=wave.open("t.wav","wb"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000); w.writeframes(b"".join(struct.pack("<h",int(3000*math.sin(i/5))) for i in range(8000*90))); w.close()
open("p.html","w").write("<audio id=a src=t.wav autoplay loop></audio><script>a.play()</script>")
edge=glob.glob(r"C:\Program Files*\Microsoft\Edge\Application\msedge.exe")[0]
subprocess.Popen([edge,"--autoplay-policy=no-user-gesture-required","--no-first-run","--user-data-dir="+os.path.abspath("prof"),"file:///"+os.path.abspath("p.html").replace("\\","/")]); time.sleep(12)
def show(t):
    try: print("---", t, [(s.name.split("|")[-2][-30:] if "|" in s.name else s.name[-30:], round(s.get(),2)) for s in dim._sounds()], flush=True)
    except Exception as e: print("--- Error", t, repr(e)[:200], flush=True)
show("before"); d=dim.Dimmer(os.path.abspath("d.json")); time.sleep(.5); d.down(); time.sleep(1); show("down"); d.up(); time.sleep(2); show("after")
