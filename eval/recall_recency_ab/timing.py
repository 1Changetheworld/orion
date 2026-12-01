import sys,types,time,importlib.util,copy
sys.modules["orion_substrate"]=types.SimpleNamespace(publish=lambda *a,**k:None,memory_recalled_subject=lambda:"x")
sys.path.insert(0,"/Users/servermac/orion-code")
from pathlib import Path
for w in ("old","new"):
    spec=importlib.util.spec_from_file_location("m"+w,f"/tmp/recency/{w}/orion_brain_portable.py");m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
    G=m.GraphMemory();G.load(Path("graph_snapshot.json"))
    qs=["[VOICE] What is the GEN 103 attendance policy?","[VOICE] Where do I stand in my classes right now?","[VOICE] How can we improve you? I want you to be better at remembering what I just said."]
    G.recall(query=qs[0],limit=5)  # warm (fills token cache on new)
    t=time.perf_counter(); 
    for i in range(10):
        for q in qs: G.recall(query=q,limit=5)
    print(w,"avg recall ms %.1f"%((time.perf_counter()-t)*1000/30))
