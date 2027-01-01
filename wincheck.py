import subprocess, sys, time, wave, struct, math, os, asyncio, glob
import music
music.prepare(); import importlib; importlib.invalidate_caches()
print("--- manager", music._manager(), flush=True)
t=time.time(); print("--- now", music.now_playing(), round(time.time()-t,2), flush=True)
w=wave.open("t.wav","wb"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000); w.writeframes(b"".join(struct.pack("<h",int(3000*math.sin(i/5))) for i in range(8000*90))); w.close()
open("p.html","w").write("<title>x</title><audio id=a src=t.wav autoplay loop></audio><script>navigator.mediaSession.metadata=new MediaMetadata({title:'Sweater Weather',artist:'The Neighbourhood'});a.play()</script>")
edge=glob.glob(r"C:\Program Files*\Microsoft\Edge\Application\msedge.exe")[0]
subprocess.Popen([edge,"--autoplay-policy=no-user-gesture-required","--no-first-run","--user-data-dir="+os.path.abspath("prof"),"file:///"+os.path.abspath("p.html").replace("\\","/")]); time.sleep(12)
for what in ("pause","play"):
    print("--- now", music.now_playing()); t=time.time(); print("---", what, music.control(what), round(time.time()-t,2), flush=True); time.sleep(1.5); print("--- now", music.now_playing(), flush=True)
t=time.time(); print("---", music.control("louder", 40), round(time.time()-t,2))
import urllib.request
print("--- find", music.find("sweater weather"), music.find("yellow"), music.find("blinding lights by the weeknd"), flush=True)
