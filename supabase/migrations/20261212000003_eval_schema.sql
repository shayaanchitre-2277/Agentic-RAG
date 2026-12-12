-- Migration: 20261212000003_eval_schema.sql
-- Description: Phase 2 (M2.4) developer-only eval schema isolated from anon and authenticated roles.

-- 1. Create non-exposed eval schema and revoke all public/app role access
CREATE SCHEMA IF NOT EXISTS eval;

REVOKE ALL ON SCHEMA eval FROM PUBLIC;
REVOKE ALL ON SCHEMA eval FROM anon;
REVOKE ALL ON SCHEMA eval FROM authenticated;

-- 2. Create eval tables
CREATE TABLE IF NOT EXISTS eval.eval_questions (
    id TEXT PRIMARY KEY,
    question TEXT NOT NULL,
    split TEXT NOT NULL CHECK (split IN ('dev', 'test')),
    question_type TEXT NOT NULL,
    answerability TEXT NOT NULL CHECK (
        answerability IN ('answerable', 'partially_answerable', 'unanswerable')
    ),
    as_of TIMESTAMPTZ NOT NULL,
    gold_evidence JSONB NOT NULL DEFAULT '[]'::jsonb,
    gold_key_points JSONB NOT NULL DEFAULT '[]'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS eval.eval_runs (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    system_name TEXT NOT NULL,
    strategy TEXT NOT NULL,
    split TEXT NOT NULL CHECK (split IN ('dev', 'test')),
    config JSONB NOT NULL DEFAULT '{}'::jsonb,
    summary_metrics JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS eval.eval_results (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    run_id UUID NOT NULL REFERENCES eval.eval_runs(id) ON DELETE CASCADE,
    question_id TEXT NOT NULL REFERENCES eval.eval_questions(id) ON DELETE CASCADE,
    retrieved_external_ids JSONB NOT NULL DEFAULT '[]'::jsonb,
    precision_at_k DOUBLE PRECISION,
    recall_at_k DOUBLE PRECISION,
    mrr DOUBLE PRECISION,
    ndcg_at_k DOUBLE PRECISION,
    latency_ms DOUBLE PRECISION,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 3. Enforce developer-only access on all tables and sequences in eval
REVOKE ALL ON ALL TABLES IN SCHEMA eval FROM PUBLIC, anon, authenticated;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA eval FROM PUBLIC, anon, authenticated;

ALTER DEFAULT PRIVILEGES IN SCHEMA eval
    REVOKE ALL ON TABLES FROM PUBLIC, anon, authenticated;
ALTER DEFAULT PRIVILEGES IN SCHEMA eval
    REVOKE ALL ON SEQUENCES FROM PUBLIC, anon, authenticated;
