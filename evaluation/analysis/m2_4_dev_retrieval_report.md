# Retrieval Evaluation Report (`dev` split, k=5)

- **Corpus:** `evaluation/datasets/corpus_v0/` (8 chunks)
- **Questions:** 9 `dev` questions (8 answerable scored, 1 unanswerable)
- **Embedder:** `fake-bge-small-en-v1.5` | **Reranker:** `fake-cross-encoder`

| Strategy | Precision@5 | Recall@5 | MRR | nDCG@5 | Avg Latency (ms) |
| :--- | :---: | :---: | :---: | :---: | :---: |
| `dense` | 0.1500 | 0.6875 | 0.4313 | 0.4891 | 0.817 |
| `keyword` | 0.2250 | 1.0000 | 0.9375 | 0.9539 | 0.432 |
| `hybrid` | 0.2000 | 0.8750 | 0.6667 | 0.7227 | 1.228 |
| `hybrid_rerank` | 0.2250 | 1.0000 | 0.8125 | 0.8616 | 1.698 |

## Observations

- **Top-performing configuration:** `keyword` (nDCG@5=0.9539, MRR=0.9375, Recall@5=1.0000).
- **Exact-key & distractor behavior:** Keyword matching and RRF fusion preserve exact ticket identifiers (`SCRUM-5`, `SCRUM-6`, `SCRUM-7`, `XRAY-12`) and prevent semantic drift toward distractor projects (`Project X-Ray`, `Project Nova`), whereas `dense` alone under `FakeEmbedder` lacks lexical signal.
- **Reranking effect:** `hybrid_rerank` promotes chunks with high query-term coverage and exact identifier hits from the expanded hybrid pool to rank 1.
