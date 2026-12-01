"""Apply the live-beats-stale recall ranker to an orion_brain_portable.py copy.
Usage: python3 recency_patch.py <path>   (refuses unless the original anchor matches exactly once)
"""
import sys

p = sys.argv[1]
s = open(p, encoding="utf-8").read()

OLD = '''            recency_intent = bool(query_words & _RECENCY_INTENT)
            scored = []
            for nid in candidates:
                node = self.nodes[nid]
                content_words = set(node["content"].lower().split())
                tag_words = {t.lower() for t in node["tags"]}
                word_overlap = len(query_words & content_words)
                tag_overlap = len(query_words & tag_words) * 3
                text_score = word_overlap + tag_overlap
                eff_conf = decayed_confidence(
                    node, now=now, half_life_table=self.half_life_days
                )
                rank = text_score * max(eff_conf, 0.05)
'''

NEW = '''            recency_intent = bool(query_words & _RECENCY_INTENT)
            # LIVE-BEATS-STALE RANKER (2026-11-23, recall recency-weighting). The old scorer was
            # raw .split() overlap INCLUDING stopwords, no length norm, tags x3, times a decayed
            # confidence that recall itself inflates (HLR h_personal doubles on every recall, cap 5y).
            # Measured on the live graph: 300-word EXTERNAL web-study blobs and much-recalled nodes
            # beat both fresh live facts and the durable GEN 103 syllabus fact.
            # Now: rank = relevance x conf_term x recency_mult
            #   relevance    = BM25-style: sum(idf(t) * length-normalised hit) over meaningful query
            #                  terms (existing tokenize(): stopwords/punctuation out) + TAG_W * idf per tag hit
            #   conf_term    = CONF_FLOOR + (1 - CONF_FLOOR) * decayed_conf  (a modulator, not a 5x gate)
            #   recency_mult = 1 + W * 0.5 ** (age_h / HALF_H); age from created/last_confirmed_at, NEVER
            #                  last_recalled - being recalled must not make a stale node look live.
            # Tunables (env, read per call): ORION_RECALL_RECENCY_W=1.0 (0 = off),
            # ORION_RECALL_RECENCY_HALF_H=24, ORION_RECALL_CONF_FLOOR=0.5, ORION_RECALL_TAG_W=0.5,
            # ORION_RECALL_LEN_B=0.75. Full rollback, no code edit: ORION_RECALL_RANKER=legacy.
            _legacy = os.environ.get("ORION_RECALL_RANKER", "").lower() == "legacy"
            _rw = float(os.environ.get("ORION_RECALL_RECENCY_W", "1.0"))
            _rh = max(float(os.environ.get("ORION_RECALL_RECENCY_HALF_H", "24")), 0.01)
            _cf = min(max(float(os.environ.get("ORION_RECALL_CONF_FLOOR", "0.5")), 0.0), 1.0)
            _tw = float(os.environ.get("ORION_RECALL_TAG_W", "0.5"))
            _lb = min(max(float(os.environ.get("ORION_RECALL_LEN_B", "0.75")), 0.0), 1.0)
            _k1 = 1.2
            # Channel markers like "[VOICE]" are transport, not content - keep them out of matching.
            _qtext = re.sub(r"^\\s*(\\[[A-Za-z_-]+\\]\\s*)+", "", query)
            q_terms = query_words if _legacy else (set(tokenize(_qtext)) or query_words)
            _tc = self.__dict__.setdefault("_recall_tok_cache", {})

            def _ctoks(nid, node):
                c = node["content"]
                hit = _tc.get(nid)
                if hit is None or hit[0] != c:
                    hit = (c, frozenset(tokenize(c)))
                    _tc[nid] = hit
                return hit[1]

            if not _legacy:
                _df = dict.fromkeys(q_terms, 0)
                _tot = 0
                for _n in candidates:
                    _ct = _ctoks(_n, self.nodes[_n])
                    _tot += len(_ct)
                    for _t in q_terms & _ct:
                        _df[_t] += 1
                _N = max(1, len(candidates))
                _avg_len = max(1.0, _tot / _N)
                _idf = {t: math.log(1.0 + (_N - d + 0.5) / (d + 0.5)) for t, d in _df.items()}
            scored = []
            for nid in candidates:
                node = self.nodes[nid]
                tag_words = {t.lower() for t in node["tags"]}
                eff_conf = decayed_confidence(
                    node, now=now, half_life_table=self.half_life_days
                )
                if _legacy:
                    content_words = set(node["content"].lower().split())
                    text_score = (len(query_words & content_words)
                                  + len(query_words & tag_words) * 3)
                    rank = text_score * max(eff_conf, 0.05)
                else:
                    content_words = _ctoks(nid, node)
                    c_hits = q_terms & content_words
                    t_hits = q_terms & tag_words
                    text_score = len(c_hits) + len(t_hits)
                    _norm = (1.0 - _lb) + _lb * (len(content_words) / _avg_len)
                    relevance = (sum(_idf[t] for t in c_hits) * (_k1 + 1.0) / (1.0 + _k1 * _norm)
                                 + _tw * sum(_idf[t] for t in t_hits))
                    _born = node.get("last_confirmed_at") or node.get("created") or now
                    _age_h = max(0.0, (now - _born) / 3600.0)
                    rank = (relevance * (_cf + (1.0 - _cf) * max(eff_conf, 0.0))
                            * (1.0 + _rw * 0.5 ** (_age_h / _rh)))
'''

n = s.count(OLD)
if n != 1:
    sys.exit("anchor matched %d times - refusing to patch" % n)
s = s.replace(OLD, NEW)
for need in ("\nimport math", "\nimport re", "\nimport os"):
    if need not in s:
        sys.exit("module is missing %r - refusing" % need.strip())
open(p, "w", encoding="utf-8").write(s)
print("patched", p)
