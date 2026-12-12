-- ==============================================================================
-- Hybrid Retrieval SQL RPC & RLS Isolation Test Suite (Phase 2, M2.2)
-- Formatted for pgTAP (supabase test db)
-- ==============================================================================

BEGIN;

CREATE EXTENSION IF NOT EXISTS pgtap;

SELECT plan(14);

-- ==============================================================================
-- 1. Verify all 3 retrieval RPC functions exist in public schema (Tests 1-3)
-- ==============================================================================
SELECT has_function(
    'public',
    'search_chunks_dense',
    ARRAY['extensions.vector', 'integer', 'text', 'uuid[]'],
    'search_chunks_dense RPC exists'
);

SELECT has_function(
    'public',
    'search_chunks_keyword',
    ARRAY['text', 'integer', 'text', 'uuid[]'],
    'search_chunks_keyword RPC exists'
);

SELECT has_function(
    'public',
    'search_chunks_hybrid',
    ARRAY['text', 'extensions.vector', 'integer', 'integer', 'text', 'uuid[]'],
    'search_chunks_hybrid RPC exists'
);

-- ==============================================================================
-- 2. Seed User A & User B Documents + Chunks
-- ==============================================================================
SET LOCAL ROLE authenticated;
SET LOCAL "request.jwt.claims" TO '{"sub": "a0000000-0000-0000-0000-000000000001", "role": "authenticated"}';

-- User A Doc 1 (source_id = 'jira', contains SCRUM-5)
INSERT INTO public.documents (id, user_id, source_id, external_id, title, mime_type, content_hash)
VALUES (
    'a0000000-0000-0000-0000-000000000301'::uuid,
    'a0000000-0000-0000-0000-000000000001'::uuid,
    'jira',
    'SCRUM-5',
    'SCRUM-5: Payment Gateway Webhook Timeout',
    'text/plain',
    'sha256-doc-a-301'
);

-- User A Doc 2 (source_id = 'notion', general launch plan)
INSERT INTO public.documents (id, user_id, source_id, external_id, title, mime_type, content_hash)
VALUES (
    'a0000000-0000-0000-0000-000000000302'::uuid,
    'a0000000-0000-0000-0000-000000000001'::uuid,
    'notion',
    'master-plan',
    'Project X Master Plan',
    'text/markdown',
    'sha256-doc-a-302'
);

-- Chunk 1 (User A, Doc 1): Vector aligned with dim-0 [1, 0, ...], contains SCRUM-5
INSERT INTO public.document_chunks (id, document_id, user_id, chunk_index, content, content_hash, token_count, embedding, embedding_model)
VALUES (
    'a0000000-0000-0000-0000-000000000311'::uuid,
    'a0000000-0000-0000-0000-000000000301'::uuid,
    'a0000000-0000-0000-0000-000000000001'::uuid,
    0,
    'SCRUM-5 is an active High priority blocker: Payment Gateway Webhook Timeout in staging.',
    'sha256-chunk-a-311',
    14,
    ('[1.0,' || repeat('0.0,', 382) || '0.0]')::extensions.vector(384),
    'fake-bge-small-en-v1.5'
);

-- Chunk 2 (User A, Doc 2): Vector aligned with dim-383 [0, ..., 1], no SCRUM-5
INSERT INTO public.document_chunks (id, document_id, user_id, chunk_index, content, content_hash, token_count, embedding, embedding_model)
VALUES (
    'a0000000-0000-0000-0000-000000000312'::uuid,
    'a0000000-0000-0000-0000-000000000302'::uuid,
    'a0000000-0000-0000-0000-000000000001'::uuid,
    0,
    'Project X revised launch date is December 18 pending security sign-off.',
    'sha256-chunk-a-312',
    11,
    ('[' || repeat('0.0,', 383) || '1.0]')::extensions.vector(384),
    'fake-bge-small-en-v1.5'
);

-- ==============================================================================
-- 3. User A Retrieval Verification (Tests 4-11)
-- ==============================================================================
-- Test 4: Dense search ranks dim-0 chunk first when querying with dim-0 vector
SELECT is(
    (
        SELECT chunk_id
        FROM public.search_chunks_dense(('[1.0,' || repeat('0.0,', 382) || '0.0]')::extensions.vector(384), 5, NULL, NULL)
        LIMIT 1
    ),
    'a0000000-0000-0000-0000-000000000311'::uuid,
    'search_chunks_dense ranks highest cosine-similarity chunk first'
);

-- Test 5: Keyword search matches exact ticket key SCRUM-5
SELECT is(
    (
        SELECT chunk_id
        FROM public.search_chunks_keyword('SCRUM-5', 5, NULL, NULL)
        LIMIT 1
    ),
    'a0000000-0000-0000-0000-000000000311'::uuid,
    'search_chunks_keyword matches exact ticket key SCRUM-5'
);

-- Test 6: Hybrid search returns fused RRF score with SCRUM-5 chunk ranked #1
SELECT is(
    (
        SELECT chunk_id
        FROM public.search_chunks_hybrid(
            'SCRUM-5',
            ('[1.0,' || repeat('0.0,', 382) || '0.0]')::extensions.vector(384),
            5,
            60,
            NULL,
            NULL
        )
        LIMIT 1
    ),
    'a0000000-0000-0000-0000-000000000311'::uuid,
    'search_chunks_hybrid ranks SCRUM-5 chunk first with combined dense+keyword RRF'
);

-- Test 7: Hybrid search returns positive rrf_score > 0
SELECT ok(
    (
        SELECT rrf_score > 0.0
        FROM public.search_chunks_hybrid(
            'SCRUM-5',
            ('[1.0,' || repeat('0.0,', 382) || '0.0]')::extensions.vector(384),
            5,
            60,
            NULL,
            NULL
        )
        LIMIT 1
    ),
    'search_chunks_hybrid produces positive rrf_score'
);

-- Test 8: filter_source_id restricts results inside SQL (notion excludes jira chunk)
SELECT is(
    (
        SELECT COUNT(*)::integer
        FROM public.search_chunks_dense(
            ('[1.0,' || repeat('0.0,', 382) || '0.0]')::extensions.vector(384),
            10,
            'notion',
            NULL
        )
        WHERE source_id <> 'notion'
    ),
    0,
    'search_chunks_dense filter_source_id excludes non-matching sources'
);

-- Test 9: filter_source_id on keyword search returns 0 when querying SCRUM-5 with notion filter
SELECT is(
    (
        SELECT COUNT(*)::integer
        FROM public.search_chunks_keyword('SCRUM-5', 10, 'notion', NULL)
    ),
    0,
    'search_chunks_keyword filter_source_id restricts results inside SQL'
);

-- Test 10: filter_document_ids restricts hybrid search strictly to requested document UUIDs
SELECT is(
    (
        SELECT COUNT(*)::integer
        FROM public.search_chunks_hybrid(
            'Project X',
            ('[' || repeat('0.0,', 383) || '1.0]')::extensions.vector(384),
            10,
            60,
            NULL,
            ARRAY['a0000000-0000-0000-0000-000000000302'::uuid]
        )
        WHERE document_id <> 'a0000000-0000-0000-0000-000000000302'::uuid
    ),
    0,
    'search_chunks_hybrid filter_document_ids restricts results inside SQL'
);

-- Test 11: filter_document_ids returns the matching document chunk
SELECT is(
    (
        SELECT COUNT(*)::integer
        FROM public.search_chunks_hybrid(
            'launch',
            ('[' || repeat('0.0,', 383) || '1.0]')::extensions.vector(384),
            10,
            60,
            NULL,
            ARRAY['a0000000-0000-0000-0000-000000000302'::uuid]
        )
    ),
    1,
    'search_chunks_hybrid returns matching chunk within filter_document_ids'
);

-- ==============================================================================
-- 4. User B Cross-User RLS Isolation on All 3 RPCs (Tests 12-14)
-- ==============================================================================
SET LOCAL ROLE authenticated;
SET LOCAL "request.jwt.claims" TO '{"sub": "b0000000-0000-0000-0000-000000000002", "role": "authenticated"}';

SELECT is(
    (
        SELECT COUNT(*)::integer
        FROM public.search_chunks_dense(('[1.0,' || repeat('0.0,', 382) || '0.0]')::extensions.vector(384), 10, NULL, NULL)
        WHERE document_id IN ('a0000000-0000-0000-0000-000000000301'::uuid, 'a0000000-0000-0000-0000-000000000302'::uuid)
    ),
    0,
    'User B receives 0 rows of User A chunks from search_chunks_dense'
);

SELECT is(
    (
        SELECT COUNT(*)::integer
        FROM public.search_chunks_keyword('SCRUM-5', 10, NULL, NULL)
    ),
    0,
    'User B receives 0 rows of User A chunks from search_chunks_keyword'
);

SELECT is(
    (
        SELECT COUNT(*)::integer
        FROM public.search_chunks_hybrid(
            'SCRUM-5',
            ('[1.0,' || repeat('0.0,', 382) || '0.0]')::extensions.vector(384),
            10,
            60,
            NULL,
            NULL
        )
        WHERE document_id IN ('a0000000-0000-0000-0000-000000000301'::uuid, 'a0000000-0000-0000-0000-000000000302'::uuid)
    ),
    0,
    'User B receives 0 rows of User A chunks from search_chunks_hybrid'
);

SELECT * FROM finish();

ROLLBACK;
