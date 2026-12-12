-- ==============================================================================
-- Developer-Only eval Schema Isolation Test Suite (Phase 2, M2.4)
-- Formatted for pgTAP (supabase test db)
-- ==============================================================================

BEGIN;

CREATE EXTENSION IF NOT EXISTS pgtap;

SELECT plan(15);

-- 1. Verify all 3 eval tables exist (Tests 1-3)
SELECT has_table('eval', 'eval_questions', 'eval.eval_questions table exists');
SELECT has_table('eval', 'eval_runs', 'eval.eval_runs table exists');
SELECT has_table('eval', 'eval_results', 'eval.eval_results table exists');

-- 2. Verify authenticated role cannot SELECT or INSERT into eval tables (Tests 4-9)
SET LOCAL ROLE authenticated;

SELECT throws_ok(
    $$ SELECT count(*) FROM eval.eval_questions $$,
    '42501',
    NULL,
    'authenticated cannot SELECT from eval.eval_questions'
);

SELECT throws_ok(
    $$ INSERT INTO eval.eval_questions (id, question, split, question_type, answerability, as_of)
       VALUES ('q-unauth', 'test?', 'dev', 'semantic', 'answerable', now()) $$,
    '42501',
    NULL,
    'authenticated cannot INSERT into eval.eval_questions'
);

SELECT throws_ok(
    $$ SELECT count(*) FROM eval.eval_runs $$,
    '42501',
    NULL,
    'authenticated cannot SELECT from eval.eval_runs'
);

SELECT throws_ok(
    $$ INSERT INTO eval.eval_runs (system_name, strategy, split)
       VALUES ('system_a', 'hybrid', 'dev') $$,
    '42501',
    NULL,
    'authenticated cannot INSERT into eval.eval_runs'
);

SELECT throws_ok(
    $$ SELECT count(*) FROM eval.eval_results $$,
    '42501',
    NULL,
    'authenticated cannot SELECT from eval.eval_results'
);

SELECT throws_ok(
    $$ INSERT INTO eval.eval_results (run_id, question_id)
       VALUES (gen_random_uuid(), 'q-unauth') $$,
    '42501',
    NULL,
    'authenticated cannot INSERT into eval.eval_results'
);

-- 3. Verify anon role cannot SELECT or INSERT into eval tables (Tests 10-15)
RESET ROLE;
SET LOCAL ROLE anon;

SELECT throws_ok(
    $$ SELECT count(*) FROM eval.eval_questions $$,
    '42501',
    NULL,
    'anon cannot SELECT from eval.eval_questions'
);

SELECT throws_ok(
    $$ INSERT INTO eval.eval_questions (id, question, split, question_type, answerability, as_of)
       VALUES ('q-anon', 'test?', 'dev', 'semantic', 'answerable', now()) $$,
    '42501',
    NULL,
    'anon cannot INSERT into eval.eval_questions'
);

SELECT throws_ok(
    $$ SELECT count(*) FROM eval.eval_runs $$,
    '42501',
    NULL,
    'anon cannot SELECT from eval.eval_runs'
);

SELECT throws_ok(
    $$ INSERT INTO eval.eval_runs (system_name, strategy, split)
       VALUES ('system_a', 'hybrid', 'dev') $$,
    '42501',
    NULL,
    'anon cannot INSERT into eval.eval_runs'
);

SELECT throws_ok(
    $$ SELECT count(*) FROM eval.eval_results $$,
    '42501',
    NULL,
    'anon cannot SELECT from eval.eval_results'
);

SELECT throws_ok(
    $$ INSERT INTO eval.eval_results (run_id, question_id)
       VALUES (gen_random_uuid(), 'q-anon') $$,
    '42501',
    NULL,
    'anon cannot INSERT into eval.eval_results'
);

SELECT * FROM finish();

ROLLBACK;
