"""
Offline unit tests for Phase 2 Milestone M2.4:
  - Hand-computed precision@k, recall@k, MRR, and nDCG@k metric verification
  - Gold-evidence span/key-phrase matching across re-chunking
  - Dataset v0 integrity (30 questions, 9 dev / 21 test, valid external_ids & verbatim key phrases)
  - End-to-end offline retrieval evaluation harness generating CSV + Markdown reports
"""

from __future__ import annotations

import csv
import math
from pathlib import Path

import pytest

from backend.app.rag.embedding import FakeEmbedder
from backend.app.rag.rerank import FakeReranker
from evaluation.datasets.seed_corpus import (
    DEFAULT_CORPUS_DIR,
    DEFAULT_QUESTIONS_PATH,
    load_questions,
)
from evaluation.harness.metrics import (
    chunk_matches_gold,
    ndcg_at_k,
    precision_at_k,
    recall_at_k,
    reciprocal_rank,
)
from evaluation.harness.run_retrieval_eval import run_evaluation


def test_retrieval_metrics_match_hand_computed_values():
    gold = [
        {"external_id": "doc-a", "key_phrase": "december 18, 2026"},
        {"external_id": "doc-b", "key_phrase": "scrum-5 webhook timeout"},
    ]
    # Rank 1: irrelevant
    # Rank 2: matches gold[0]
    # Rank 3: irrelevant
    # Rank 4: matches gold[1]
    retrieved = [
        ("doc-x", "Unrelated distractor content."),
        ("doc-a", "Revised launch date is December 18, 2026."),
        ("doc-a", "Unrelated section without target phrase."),
        ("doc-b", "Active blocker: SCRUM-5 webhook timeout in staging."),
    ]

    # At k=4:
    # - Precision@4 = 2 / 4 = 0.5
    # - Recall@4 = 2 / 2 = 1.0
    # - MRR = 1 / 2 = 0.5
    # - DCG@4 = 1/log2(2+1) + 1/log2(4+1) = 1/log2(3) + 1/log2(5)
    # - IDCG@4 = 1/log2(2) + 1/log2(3)
    expected_dcg = (1.0 / math.log2(3)) + (1.0 / math.log2(5))
    expected_idcg = 1.0 + (1.0 / math.log2(3))

    assert precision_at_k(retrieved, gold, k=4) == pytest.approx(0.5)
    assert recall_at_k(retrieved, gold, k=4) == pytest.approx(1.0)
    assert reciprocal_rank(retrieved, gold) == pytest.approx(0.5)
    assert ndcg_at_k(retrieved, gold, k=4) == pytest.approx(expected_dcg / expected_idcg)

    # Zero-hit & empty-gold edge cases
    no_hits = [("doc-z", "nothing relevant")]
    assert precision_at_k(no_hits, gold, k=3) == 0.0
    assert recall_at_k(no_hits, gold, k=3) == 0.0
    assert reciprocal_rank(no_hits, gold) == 0.0
    assert ndcg_at_k(no_hits, gold, k=3) == 0.0

    assert precision_at_k(retrieved, [], k=3) == 0.0
    assert recall_at_k(retrieved, [], k=3) == 0.0
    assert reciprocal_rank(retrieved, []) == 0.0
    assert ndcg_at_k(retrieved, [], k=3) == 0.0


def test_gold_evidence_key_phrase_matching_resists_rechunking():
    gold = [{"external_id": "project_x_master_plan", "key_phrase": "December 18, 2026"}]
    # Simulated re-chunked text with line breaks & mixed casing
    chunk_text = "The revised\n  target launch date is DECEMBER 18, 2026 for Project X."
    assert chunk_matches_gold("project_x_master_plan", chunk_text, gold) == {0}
    assert chunk_matches_gold("distractor_project_xray", chunk_text, gold) == set()


def test_questions_v0_dataset_integrity_and_verbatim_gold_phrases():
    questions = load_questions(DEFAULT_QUESTIONS_PATH)
    assert len(questions) == 30

    dev_qs = [q for q in questions if q["split"] == "dev"]
    test_qs = [q for q in questions if q["split"] == "test"]
    assert len(dev_qs) == 9
    assert len(test_qs) == 21

    corpus_docs = {
        p.stem: " ".join(p.read_text(encoding="utf-8").lower().split())
        for p in DEFAULT_CORPUS_DIR.glob("*.md")
    }
    assert len(corpus_docs) == 7

    for q in questions:
        if q["answerability"] == "unanswerable":
            assert q["gold_evidence"] == []
        else:
            assert len(q["gold_evidence"]) >= 1
            for item in q["gold_evidence"]:
                ext_id = item["external_id"]
                assert ext_id in corpus_docs, f"Unknown external_id {ext_id} in {q['id']}"
                norm_phrase = " ".join(item["key_phrase"].lower().split())
                assert norm_phrase in corpus_docs[ext_id], (
                    f"Phrase '{item['key_phrase']}' missing from {ext_id} for {q['id']}"
                )


def test_offline_retrieval_harness_generates_reports(tmp_path: Path):
    summaries, csv_path, md_path = run_evaluation(
        split="dev",
        k=5,
        output_dir=tmp_path,
        embedder=FakeEmbedder(),
        reranker=FakeReranker(),
    )

    assert len(summaries) == 4
    assert [s.strategy for s in summaries] == ["dense", "keyword", "hybrid", "hybrid_rerank"]
    assert csv_path.exists()
    assert md_path.exists()

    with csv_path.open("r", encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    # 4 strategies * 9 dev questions = 36 rows
    assert len(rows) == 36

    md_text = md_path.read_text(encoding="utf-8")
    assert "`hybrid_rerank`" in md_text
    assert "Precision@5" in md_text
    assert "nDCG@5" in md_text
