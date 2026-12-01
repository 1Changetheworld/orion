"""Read-only recall A/B harness. Loads a SNAPSHOT of the graph, stubs the substrate
publisher (no NATS events), deep-copies before every query (strengthen side effects
never persist), never calls save()."""
import sys, types, copy, json, time, importlib.util
from pathlib import Path
sys.modules["orion_substrate"] = types.SimpleNamespace(publish=lambda *a, **k: None,
                                                       memory_recalled_subject=lambda: "x")
def load_mod(path, name):
    sys.path.insert(0, "/Users/servermac/orion-code")
    spec = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m); return m
which = sys.argv[1]            # old|new
snap = Path(sys.argv[2])
queries = json.load(open(sys.argv[3]))
extra = json.load(open(sys.argv[4])) if len(sys.argv) > 4 else []
m = load_mod(("/Users/servermac/orion-code/orion_brain_portable.py" if which == "live" else f"/tmp/recency/{which}/orion_brain_portable.py"), "obp_test")
G = m.GraphMemory(); G.load(snap)
now = time.time()
for e in extra:                 # synthetic nodes injected into the in-memory copy only
    nid = max(G.nodes) + 1 if G.nodes else 0
    node = {"content": e["content"], "type": e.get("type", "fact"), "confidence": e.get("confidence", 0.9),
            "tags": set(t.lower() for t in e["tags"]), "created": now - e["age_s"],
            "last_confirmed_at": now - e["age_s"], "source_strength": 0.5}
    for k in ("h_personal", "recall_count"):
        if k in e: node[k] = e[k]
    G.nodes[nid] = node
    for t in node["tags"]: G.tag_index[t].add(nid)
    G.type_index[node["type"]].add(nid)
base = copy.deepcopy(G.nodes)
for q in queries:
    G.nodes = copy.deepcopy(base)
    res = G.recall(query=q, limit=5)
    print("Q:", q)
    for n in res:
        a = (now - (n.get("last_confirmed_at") or n.get("created"))) / 86400
        print("   %5.1fd %-11s %s" % (a, n.get("type"), n["content"][:110].replace("\n", " ")))
