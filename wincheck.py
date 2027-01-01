import sys,subprocess; sys.stdout.reconfigure(encoding="ascii", errors="backslashreplace")
subprocess.run([sys.executable,"-m","pip","install","-q","sounddevice==0.5.6","numpy"])
import sounddevice as sd, voice_worker, time
def q(): 
    try: return sd.query_devices(kind="input")["name"]
    except Exception as e: return "ERR "+str(e)
svc=lambda a: subprocess.run(f"powershell -c {a}-Service -Force Audiosrv",shell=True,capture_output=True) if a=="Stop" else subprocess.run("powershell -c Start-Service Audiosrv",shell=True,capture_output=True)
print("--- with sound:",q()); svc("Stop"); sd._terminate(); sd._initialize(); print("--- off at start:",q())
m=voice_worker.Microphone(sd)
try: m.open(lambda *a:None); print("--- opened?!")
except Exception as e: print("--- off:",e)
svc("Start"); time.sleep(4); print("--- on again, old list:",q())
try:
    got=[]; s=m.open(lambda d,*a: got.append(len(d))); s.start(); time.sleep(1); s.stop(); s.close(); print("--- after plugging in: heard",len(got),"pieces",q())
except Exception as e: print("--- FAIL",e)
