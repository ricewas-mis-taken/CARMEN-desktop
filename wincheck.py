import sys; sys.stdout.reconfigure(encoding="ascii", errors="backslashreplace")
import subprocess, time, os, wave, struct, math
subprocess.run([sys.executable,"-m","pip","install","-q","--only-binary=:all:","pycaw==20260927"])
import computer
def t(label, f):
    a=time.time()
    try: r=f()
    except Exception as e: r="ERROR "+repr(e)[:220]
    print("---", label, "->", r if not isinstance(r,str) else r.replace("\n"," / "), round(time.time()-a,2), flush=True); return r
n=subprocess.Popen(["notepad.exe"]); time.sleep(3)
for l in ("Chinese","English","Spanish","English","Chinese","japanese","Chinese","English"): t("type "+l, lambda: computer.set_typing(l)); t(" now", computer.typing_language)
w=wave.open("t.wav","wb"); w.setnchannels(1); w.setsampwidth(2); w.setframerate(44100); w.writeframes(b"".join(struct.pack("<h",int(3000*math.sin(i/20))) for i in range(44100*3))); w.close()
play=lambda: subprocess.Popen(["powershell","-Command","$p=New-Object Media.SoundPlayer '"+os.path.abspath("t.wav")+"';$p.PlayLooping();Start-Sleep 60"])
t("outputs", computer.outputs); t("mixer", computer.mixer)
t("set silent app", lambda: computer.set_app("powershell", to=30))
p=play(); time.sleep(6); t("mixer", computer.mixer)
t("to 55", lambda: computer.set_app("PowerShell", to=55)); t("by -20", lambda: computer.set_app("powershell", by=-20)); t("mute", lambda: computer.set_app("powershell", mute=True)); t("mixer", computer.mixer)
t("louder unmutes", lambda: computer.set_app("powershell", to=80)); t("unmute", lambda: computer.set_app("powershell", mute=False)); t("mixer", computer.mixer)
t("all 42", lambda: computer.set_all(to=42)); t("all by 5", lambda: computer.set_all(by=5)); t("all mute", lambda: computer.set_all(mute=True)); t("all unmute", lambda: computer.set_all(mute=False))
o=computer.outputs() or [("x",0)]; t("output", lambda: computer.set_output(str(o[0][0]).split()[0])); t("output none", lambda: computer.set_output("airpods"))
t("mic off", lambda: computer.set_mic(True)); t("mic on", lambda: computer.set_mic(False))
