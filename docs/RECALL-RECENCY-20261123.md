# Recall recency-weighting (live beats stale) - 2026-11-23

File changed: orion_brain_portable.py, GraphMemory.recall() scoring block only.
Backup: orion_brain_portable.py.bak-recency-20261123 (byte-identical pre-change copy).
Path served: orion_recall MCP tool -> _handle_orion_recall -> brain.graph.recall().
This is what the UserPromptSubmit inject hook (orion-memory block) and every
/v1/call orion_recall client sees.

## Diagnosis (measured on a snapshot of the live graph, 4498 nodes)
1. Relevance = raw .split() overlap INCLUDING stopwords ("what/is/the/my"), with
   punctuation glued to tokens and no length normalisation. EXTERNAL web-study nodes
   (median 312 words vs 15 for the graph) won almost every query on stopwords alone.
   For "What is the GEN 103 attendance policy?" the real GEN 103 fact never made top 5.
2. Confidence term is inflated by recall itself: _strengthen_recalled doubles
   h_personal on every timely recall (cap 1825 days), and the inject hook recalls on
   EVERY prompt. Winners stop decaying (rich-get-richer); an unrecalled durable fact
   decays on the 30-day fact schedule (GEN 103 fact = 0.19 vs a web blob at 0.88).
3. Recency only applied when the query contained words like "today/recent/just".
4. Tag hits counted x3 with no rarity weighting.

## New rank
    rank = relevance * conf_term * recency_mult
    relevance    = sum idf(t) * BM25 length-normalised hit (k1=1.2), meaningful terms only
                   (existing tokenize()), + TAG_W * idf(t) per tag hit; leading "[VOICE]"-style
                   channel markers are stripped from the query
    conf_term    = CONF_FLOOR + (1 - CONF_FLOOR) * decayed_confidence
    recency_mult = 1 + W * 0.5 ** (age_hours / HALF_H)
                   age from created / last_confirmed_at, NEVER last_recalled
The existing recency-intent boost, dedup, superseded/private filters, broad-query
fallback and honest-empty behaviour are unchanged.

## Tuning (environment of the brain-service process, read on every call)
    ORION_RECALL_RECENCY_W       1.0   strength of the live boost (0 = off; 1.0 = up to 2x for brand-new)
    ORION_RECALL_RECENCY_HALF_H  24    hours until the boost halves (24h-old = 1.5x, 3 days ~1.1x)
    ORION_RECALL_CONF_FLOOR      0.5   how much decayed confidence can down-weight (1.0 = ignore conf)
    ORION_RECALL_TAG_W           0.5   weight of tag hits relative to content hits
    ORION_RECALL_LEN_B           0.75  length normalisation (0 = none)
    ORION_RECALL_RANKER=legacy         instant full rollback; output verified identical to the old code
Set them in the com.orion.brain-service launchd plist EnvironmentVariables, then restart it.

## Verified (eval/recall_recency_ab/)
- GEN 103 live (10 min) vs old consolidated, 3 phrasings, weakly tagged live node:
  old = live at #3, #4, or missing from the top 5; new = live #1 every time, old fact kept at #2-4.
- Close call (stale node recalled 20x, h_personal capped, matching tags) vs live node:
  W=0 -> stale #1; W=1.0 -> live #1; old ranker -> live not in top 3. Recency term is load-bearing.
- Durable facts improved: "What is my major?" old = 5 web blobs, new = CS at UofL.
  "Tailscale IP of COMMAND" new = 100.109.99.21 at #1. Name recall unchanged.
- Latency 23.8 ms -> 13.9 ms per recall (token cache).

## Takes effect when
com.orion.brain-service (and any other process importing orion_brain_portable) is
restarted. Not restarted by this change.

## Not changed (follow-up candidates)
- HLR plasticity still inflates h_personal on every hook recall. The ranker now limits its
  effect (conf floor + explicit recency), but the stored h_personal values keep growing.
  Options: do not strengthen on passive inject-hook recalls, or only on recalls that were used.
- Type half-lives: task = 0.5 day, project = 1 day, so a live school snapshot from yesterday
  already sits at ~0.26 confidence. That's intentional for in-flight state but worth a look.
