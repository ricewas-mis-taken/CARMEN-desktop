import facts, time
for q in ("how is the Qualcomm stock today","how was the stock market today","check bitcoin","how is QQQ stock"):
    t=time.time(); print("---", q, "|", facts.look_up(q), round(time.time()-t,2), flush=True)
