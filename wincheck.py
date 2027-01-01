import sys; sys.stdout.reconfigure(encoding="ascii", errors="backslashreplace")
import subprocess, time, threading, traceback
subprocess.run([sys.executable,"-m","pip","install","-q","--only-binary=:all:","pycaw==20260927"])
import computer, ctypes
def t(label, f):
    a=time.time()
    try: r=f()
    except Exception as e: r="ERROR "+repr(e)[:220]
    print("---", label, "->", r if not isinstance(r,str) else r.replace("\n"," / "), round(time.time()-a,2), flush=True)
n=subprocess.Popen(["notepad.exe"]); time.sleep(3)
u=computer._user32()
t("keyboards", lambda: [hex(k&0xffffffff) for k in computer._keyboards(u)])
t("typing now", computer.typing_language)
for l in ("Chinese","English","Spanish","English","Chinese","japanese"): t("type "+l, lambda: computer.set_typing(l)); t(" now", computer.typing_language)
t("windows zh", lambda: computer._shell("(Get-InstalledLanguage).LanguageId -join ','"))
t("dark", lambda: computer.set_dark(True))
t("outputs", computer.outputs); t("mixer", computer.mixer)
