-- ==============================================================================
-- Knowledge & Evidence RLS, Append-Only & Idempotency Test Suite (Phase 2, M2.1)
-- Formatted for pgTAP (supabase test db)
-- ==============================================================================

BEGIN;

CREATE EXTENSION IF NOT EXISTS pgtap;

-- Plan: Exactly 28 assertions
SELECT plan(28);

-- ==============================================================================
-- 1. Verify RLS is enabled on all 4 knowledge & evidence tables (Tests 1-4)
-- ==============================================================================
SELECT ok(
    (SELECT relrowsecurity FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relname = 'documents'),
    'documents table has RLS enabled'
);

SELECT ok(
    (SELECT relrowsecurity FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relname = 'document_chunks'),
    'document_chunks table has RLS enabled'
);

SELECT ok(
    (SELECT relrowsecurity FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relname = 'retrieved_items'),
    'retrieved_items table has RLS enabled'
);

SELECT ok(
    (SELECT relrowsecurity FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relname = 'evidence_links'),
    'evidence_links table has RLS enabled'
);

-- ==============================================================================
-- 2. User A: Insert & Read Own Knowledge & Evidence Resources (Tests 5-8)
-- ==============================================================================
SET LOCAL ROLE authenticated;
SET LOCAL "request.jwt.claims" TO '{"sub": "a0000000-0000-0000-0000-000000000001", "role": "authenticated"}';

-- Dedicated parent records for User A (isolated UUIDs ...0101..0103)
INSERT INTO public.conversations (id, user_id, title)
VALUES ('a0000000-0000-0000-0000-000000000101'::uuid, 'a0000000-0000-0000-0000-000000000001'::uuid, 'User A Knowledge Conversation');

INSERT INTO public.messages (id, conversation_id, user_id, role, content)
VALUES ('a0000000-0000-0000-0000-000000000102'::uuid, 'a0000000-0000-0000-0000-000000000101'::uuid, 'a0000000-0000-0000-0000-000000000001'::uuid, 'assistant', 'Cited response [1]');

INSERT INTO public.runs (id, conversation_id, message_id, user_id, pipeline, status)
VALUES ('a0000000-0000-0000-0000-000000000103'::uuid, 'a0000000-0000-0000-0000-000000000101'::uuid, 'a0000000-0000-0000-0000-000000000102'::uuid, 'a0000000-0000-0000-0000-000000000001'::uuid, 'system_a', 'completed');

-- User A document & chunk (normalized 384-dim unit vector)
INSERT INTO public.documents (id, user_id, source_id, external_id, title, mime_type, content_hash, storage_path)
VALUES (
    'a0000000-0000-0000-0000-000000000111'::uuid,
    'a0000000-0000-0000-0000-000000000001'::uuid,
    'local_upload',
    'doc-a-001',
    'User A Spec Document',
    'text/markdown',
    'sha256-doc-a-001',
    'a0000000-0000-0000-0000-000000000001/doc-a-001.md'
);

INSERT INTO public.document_chunks (id, document_id, user_id, chunk_index, content, content_hash, token_count, embedding, embedding_model)
VALUES (
    'a0000000-0000-0000-0000-000000000112'::uuid,
    'a0000000-0000-0000-0000-000000000111'::uuid,
    'a0000000-0000-0000-0000-000000000001'::uuid,
    0,
    'Deterministic chunk content for hybrid retrieval testing.',
    'sha256-chunk-a-000',
    8,
    ('[' || repeat('0.0,', 383) || '1.0]')::extensions.vector(384),
    'BAAI/bge-small-en-v1.5'
);

-- User A retrieved_items: one linked to run_id + chunk_id, one standalone (NULL run_id, NULL chunk_id)
INSERT INTO public.retrieved_items (id, user_id, run_id, chunk_id, source_type, external_id, title, content, content_hash)
VALUES (
    'a0000000-0000-0000-0000-000000000113'::uuid,
    'a0000000-0000-0000-0000-000000000001'::uuid,
    'a0000000-0000-0000-0000-000000000103'::uuid,
    'a0000000-0000-0000-0000-000000000112'::uuid,
    'local_upload',
    'doc-a-001#chunk-0',
    'User A Spec Document',
    'Deterministic chunk content for hybrid retrieval testing.',
    'sha256-chunk-a-000'
);

INSERT INTO public.retrieved_items (id, user_id, run_id, chunk_id, source_type, external_id, source_url, title, content, content_hash)
VALUES (
    'a0000000-0000-0000-0000-000000000114'::uuid,
    'a0000000-0000-0000-0000-000000000001'::uuid,
    NULL,
    NULL,
    'web_search',
    'https://example.local/article-1',
    'https://example.local/article-1',
    'Standalone Web Source',
    'Standalone retrieved item with NULL run_id and chunk_id.',
    'sha256-web-a-001'
);

-- User A evidence_link
INSERT INTO public.evidence_links (id, user_id, message_id, retrieved_item_id, citation_number, claim_text, support_score)
VALUES (
    'a0000000-0000-0000-0000-000000000115'::uuid,
    'a0000000-0000-0000-0000-000000000001'::uuid,
    'a0000000-0000-0000-0000-000000000102'::uuid,
    'a0000000-0000-0000-0000-000000000113'::uuid,
    1,
    'Hybrid retrieval testing uses deterministic chunk content.',
    0.95
);

-- Test 5-8: User A can SELECT own resources
SELECT is(
    (SELECT COUNT(*)::integer FROM public.documents WHERE id = 'a0000000-0000-0000-0000-000000000111'::uuid),
    1,
    'User A can read own document'
);

SELECT is(
    (SELECT COUNT(*)::integer FROM public.document_chunks WHERE id = 'a0000000-0000-0000-0000-000000000112'::uuid),
    1,
    'User A can read own document_chunk'
);

SELECT is(
    (SELECT COUNT(*)::integer FROM public.retrieved_items WHERE id IN ('a0000000-0000-0000-0000-000000000113'::uuid, 'a0000000-0000-0000-0000-000000000114'::uuid)),
    2,
    'User A can read own retrieved_items (both FK-linked and NULL-FK standalone)'
);

SELECT is(
    (SELECT COUNT(*)::integer FROM public.evidence_links WHERE id = 'a0000000-0000-0000-0000-000000000115'::uuid),
    1,
    'User A can read own evidence_link'
);

-- ==============================================================================
-- 3. Uniqueness / Idempotency Constraints as User A (Tests 9-11)
-- ==============================================================================
SELECT throws_ok(
    $$ INSERT INTO public.document_chunks (document_id, user_id, chunk_index, content, content_hash, token_count, embedding, embedding_model)
       VALUES (
           'a0000000-0000-0000-0000-000000000111'::uuid,
           'a0000000-0000-0000-0000-000000000001'::uuid,
           1,
           'Duplicate hash in different index',
           'sha256-chunk-a-000',
           5,
           ('[' || repeat('0.0,', 383) || '1.0]')::extensions.vector(384),
           'BAAI/bge-small-en-v1.5'
       ) $$,
    '23505',
    NULL,
    'Duplicate (document_id, content_hash) in document_chunks raises 23505'
);

SELECT throws_ok(
    $$ INSERT INTO public.document_chunks (document_id, user_id, chunk_index, content, content_hash, token_count, embedding, embedding_model)
       VALUES (
           'a0000000-0000-0000-0000-000000000111'::uuid,
           'a0000000-0000-0000-0000-000000000001'::uuid,
           0,
           'Different content in same chunk_index',
           'sha256-chunk-a-different',
           5,
           ('[' || repeat('0.0,', 383) || '1.0]')::extensions.vector(384),
           'BAAI/bge-small-en-v1.5'
       ) $$,
    '23505',
    NULL,
    'Duplicate (document_id, chunk_index) in document_chunks raises 23505'
);

SELECT throws_ok(
    $$ INSERT INTO public.documents (user_id, source_id, external_id, title, content_hash)
       VALUES (
           'a0000000-0000-0000-0000-000000000001'::uuid,
           'local_upload',
           'doc-a-001',
           'Duplicate external_id document',
           'sha256-doc-a-other'
       ) $$,
    '23505',
    NULL,
    'Duplicate (user_id, source_id, external_id) in documents raises 23505'
);

-- ==============================================================================
-- 4. Append-Only Enforcement as Owner User A (Tests 12-15)
-- ==============================================================================
DO $$
DECLARE
    affected integer;
BEGIN
    UPDATE public.retrieved_items SET title = 'Tampered' WHERE id = 'a0000000-0000-0000-0000-000000000113'::uuid;
    GET DIAGNOSTICS affected = ROW_COUNT;
    IF affected <> 0 THEN RAISE EXCEPTION 'UPDATE on retrieved_items affected % rows', affected; END IF;
END $$;
SELECT pass('User A cannot UPDATE own retrieved_items (append-only: 0 rows affected)');

DO $$
DECLARE
    affected integer;
BEGIN
    DELETE FROM public.retrieved_items WHERE id = 'a0000000-0000-0000-0000-000000000113'::uuid;
    GET DIAGNOSTICS affected = ROW_COUNT;
    IF affected <> 0 THEN RAISE EXCEPTION 'DELETE on retrieved_items affected % rows', affected; END IF;
END $$;
SELECT pass('User A cannot DELETE own retrieved_items (append-only: 0 rows affected)');

DO $$
DECLARE
    affected integer;
BEGIN
    UPDATE public.evidence_links SET claim_text = 'Tampered' WHERE id = 'a0000000-0000-0000-0000-000000000115'::uuid;
    GET DIAGNOSTICS affected = ROW_COUNT;
    IF affected <> 0 THEN RAISE EXCEPTION 'UPDATE on evidence_links affected % rows', affected; END IF;
END $$;
SELECT pass('User A cannot UPDATE own evidence_links (append-only: 0 rows affected)');

DO $$
DECLARE
    affected integer;
BEGIN
    DELETE FROM public.evidence_links WHERE id = 'a0000000-0000-0000-0000-000000000115'::uuid;
    GET DIAGNOSTICS affected = ROW_COUNT;
    IF affected <> 0 THEN RAISE EXCEPTION 'DELETE on evidence_links affected % rows', affected; END IF;
END $$;
SELECT pass('User A cannot DELETE own evidence_links (append-only: 0 rows affected)');

-- ==============================================================================
-- 5. User B: Cross-User Isolation & FK Write Blocking (Tests 16-28)
-- ==============================================================================
SET LOCAL ROLE authenticated;
SET LOCAL "request.jwt.claims" TO '{"sub": "b0000000-0000-0000-0000-000000000002", "role": "authenticated"}';

-- 5a. SELECT across User A records must return 0 rows (Tests 16-19)
SELECT is(
    (SELECT COUNT(*)::integer FROM public.documents WHERE user_id = 'a0000000-0000-0000-0000-000000000001'::uuid),
    0,
    'User B gets 0 rows on SELECT from User A documents'
);

SELECT is(
    (SELECT COUNT(*)::integer FROM public.document_chunks WHERE user_id = 'a0000000-0000-0000-0000-000000000001'::uuid),
    0,
    'User B gets 0 rows on SELECT from User A document_chunks'
);

SELECT is(
    (SELECT COUNT(*)::integer FROM public.retrieved_items WHERE user_id = 'a0000000-0000-0000-0000-000000000001'::uuid),
    0,
    'User B gets 0 rows on SELECT from User A retrieved_items'
);

SELECT is(
    (SELECT COUNT(*)::integer FROM public.evidence_links WHERE user_id = 'a0000000-0000-0000-0000-000000000001'::uuid),
    0,
    'User B gets 0 rows on SELECT from User A evidence_links'
);

-- 5b. UPDATE & DELETE against User A documents & document_chunks (0 rows affected) (Tests 20-23)
DO $$
DECLARE
    affected integer;
BEGIN
    UPDATE public.documents SET title = 'Hacked' WHERE id = 'a0000000-0000-0000-0000-000000000111'::uuid;
    GET DIAGNOSTICS affected = ROW_COUNT;
    IF affected <> 0 THEN RAISE EXCEPTION 'User B UPDATE on documents affected % rows', affected; END IF;
END $$;
SELECT pass('User B cannot UPDATE User A document (0 rows affected)');

DO $$
DECLARE
    affected integer;
BEGIN
    DELETE FROM public.documents WHERE id = 'a0000000-0000-0000-0000-000000000111'::uuid;
    GET DIAGNOSTICS affected = ROW_COUNT;
    IF affected <> 0 THEN RAISE EXCEPTION 'User B DELETE on documents affected % rows', affected; END IF;
END $$;
SELECT pass('User B cannot DELETE User A document (0 rows affected)');

DO $$
DECLARE
    affected integer;
BEGIN
    UPDATE public.document_chunks SET content = 'Hacked' WHERE id = 'a0000000-0000-0000-0000-000000000112'::uuid;
    GET DIAGNOSTICS affected = ROW_COUNT;
    IF affected <> 0 THEN RAISE EXCEPTION 'User B UPDATE on document_chunks affected % rows', affected; END IF;
END $$;
SELECT pass('User B cannot UPDATE User A document_chunk (0 rows affected)');

DO $$
DECLARE
    affected integer;
BEGIN
    DELETE FROM public.document_chunks WHERE id = 'a0000000-0000-0000-0000-000000000112'::uuid;
    GET DIAGNOSTICS affected = ROW_COUNT;
    IF affected <> 0 THEN RAISE EXCEPTION 'User B DELETE on document_chunks affected % rows', affected; END IF;
END $$;
SELECT pass('User B cannot DELETE User A document_chunk (0 rows affected)');

-- 5c. Cross-user FK INSERT blocking (Tests 24-28)
-- Create User B's own message & retrieved_item so evidence_links FK checks test each branch independently
INSERT INTO public.conversations (id, user_id, title)
VALUES ('b0000000-0000-0000-0000-000000000201'::uuid, 'b0000000-0000-0000-0000-000000000002'::uuid, 'User B Conversation');

INSERT INTO public.messages (id, conversation_id, user_id, role, content)
VALUES ('b0000000-0000-0000-0000-000000000202'::uuid, 'b0000000-0000-0000-0000-000000000201'::uuid, 'b0000000-0000-0000-0000-000000000002'::uuid, 'assistant', 'User B message');

INSERT INTO public.retrieved_items (id, user_id, run_id, chunk_id, source_type, external_id, title, content, content_hash)
VALUES (
    'b0000000-0000-0000-0000-000000000213'::uuid,
    'b0000000-0000-0000-0000-000000000002'::uuid,
    NULL,
    NULL,
    'web_search',
    'https://example.local/user-b-1',
    'User B Item',
    'User B owned retrieved item',
    'sha256-web-b-001'
);

-- Test 24: User B cannot INSERT chunk referencing User A's document_id
SELECT throws_ok(
    $$ INSERT INTO public.document_chunks (document_id, user_id, chunk_index, content, content_hash, token_count, embedding, embedding_model)
       VALUES (
           'a0000000-0000-0000-0000-000000000111'::uuid,
           'b0000000-0000-0000-0000-000000000002'::uuid,
           99,
           'Injected chunk',
           'sha256-injected-chunk',
           2,
           ('[' || repeat('0.0,', 383) || '1.0]')::extensions.vector(384),
           'BAAI/bge-small-en-v1.5'
       ) $$,
    '42501',
    NULL,
    'User B cannot insert document_chunk referencing User A document_id'
);

-- Test 25: User B cannot INSERT retrieved_item referencing User A's run_id
SELECT throws_ok(
    $$ INSERT INTO public.retrieved_items (user_id, run_id, chunk_id, source_type, external_id, title, content, content_hash)
       VALUES (
           'b0000000-0000-0000-0000-000000000002'::uuid,
           'a0000000-0000-0000-0000-000000000103'::uuid,
           NULL,
           'local_upload',
           'injected-run-ref',
           'Injected Run Item',
           'Injected content',
           'sha256-injected-run'
       ) $$,
    '42501',
    NULL,
    'User B cannot insert retrieved_item referencing User A run_id'
);

-- Test 26: User B cannot INSERT retrieved_item referencing User A's chunk_id
SELECT throws_ok(
    $$ INSERT INTO public.retrieved_items (user_id, run_id, chunk_id, source_type, external_id, title, content, content_hash)
       VALUES (
           'b0000000-0000-0000-0000-000000000002'::uuid,
           NULL,
           'a0000000-0000-0000-0000-000000000112'::uuid,
           'local_upload',
           'injected-chunk-ref',
           'Injected Chunk Item',
           'Injected content',
           'sha256-injected-chunk-ref'
       ) $$,
    '42501',
    NULL,
    'User B cannot insert retrieved_item referencing User A chunk_id'
);

-- Test 27: User B cannot INSERT evidence_link referencing User A's message_id
SELECT throws_ok(
    $$ INSERT INTO public.evidence_links (user_id, message_id, retrieved_item_id, citation_number, claim_text, support_score)
       VALUES (
           'b0000000-0000-0000-0000-000000000002'::uuid,
           'a0000000-0000-0000-0000-000000000102'::uuid,
           'b0000000-0000-0000-0000-000000000213'::uuid,
           1,
           'Injected citation on User A message',
           0.5
       ) $$,
    '42501',
    NULL,
    'User B cannot insert evidence_link referencing User A message_id'
);

-- Test 28: User B cannot INSERT evidence_link referencing User A's retrieved_item_id
SELECT throws_ok(
    $$ INSERT INTO public.evidence_links (user_id, message_id, retrieved_item_id, citation_number, claim_text, support_score)
       VALUES (
           'b0000000-0000-0000-0000-000000000002'::uuid,
           'b0000000-0000-0000-0000-000000000202'::uuid,
           'a0000000-0000-0000-0000-000000000113'::uuid,
           1,
           'Injected citation referencing User A retrieved_item',
           0.5
       ) $$,
    '42501',
    NULL,
    'User B cannot insert evidence_link referencing User A retrieved_item_id'
);

-- ==============================================================================
-- Finish Test Suite
-- ==============================================================================
SELECT * FROM finish();

ROLLBACK;
