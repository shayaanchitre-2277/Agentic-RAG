-- Migration: 20261212000002_hybrid_retrieval_functions.sql
-- Description: Phase 2 (M2.2) SECURITY INVOKER dense, keyword, and hybrid RRF search RPC functions.

-- 1. Dense Vector Search (Cosine Similarity)
CREATE OR REPLACE FUNCTION public.search_chunks_dense(
    query_embedding extensions.vector(384),
    match_count integer DEFAULT 10,
    filter_source_id text DEFAULT NULL,
    filter_document_ids uuid[] DEFAULT NULL
)
RETURNS TABLE (
    chunk_id uuid,
    document_id uuid,
    source_id text,
    external_id text,
    title text,
    chunk_index integer,
    content text,
    metadata jsonb,
    dense_score double precision
)
LANGUAGE sql
STABLE
SECURITY INVOKER
SET search_path = public, extensions, pg_temp
AS $$
    SELECT
        dc.id AS chunk_id,
        dc.document_id,
        d.source_id,
        d.external_id,
        d.title,
        dc.chunk_index,
        dc.content,
        dc.metadata,
        (1.0 - (dc.embedding <=> query_embedding))::double precision AS dense_score
    FROM public.document_chunks dc
    INNER JOIN public.documents d ON d.id = dc.document_id
    WHERE dc.embedding IS NOT NULL
      AND (filter_source_id IS NULL OR d.source_id = filter_source_id)
      AND (filter_document_ids IS NULL OR dc.document_id = ANY(filter_document_ids))
    ORDER BY dc.embedding <=> query_embedding ASC, dc.chunk_index ASC
    LIMIT GREATEST(match_count, 1);
$$;

-- 2. Full-Text Keyword Search (websearch_to_tsquery with plainto_tsquery fallback)
CREATE OR REPLACE FUNCTION public.search_chunks_keyword(
    query_text text,
    match_count integer DEFAULT 10,
    filter_source_id text DEFAULT NULL,
    filter_document_ids uuid[] DEFAULT NULL
)
RETURNS TABLE (
    chunk_id uuid,
    document_id uuid,
    source_id text,
    external_id text,
    title text,
    chunk_index integer,
    content text,
    metadata jsonb,
    keyword_score double precision
)
LANGUAGE plpgsql
STABLE
SECURITY INVOKER
SET search_path = public, extensions, pg_temp
AS $$
DECLARE
    cleaned_query text := COALESCE(BTRIM(query_text), '');
    tsq tsquery;
BEGIN
    IF cleaned_query = '' THEN
        RETURN;
    END IF;

    tsq := websearch_to_tsquery('english', cleaned_query);
    IF tsq = ''::tsquery THEN
        tsq := plainto_tsquery('english', cleaned_query);
    END IF;

    IF tsq = ''::tsquery THEN
        RETURN;
    END IF;

    RETURN QUERY
    SELECT
        dc.id AS chunk_id,
        dc.document_id,
        d.source_id,
        d.external_id,
        d.title,
        dc.chunk_index,
        dc.content,
        dc.metadata,
        ts_rank_cd(dc.tsv, tsq)::double precision AS keyword_score
    FROM public.document_chunks dc
    INNER JOIN public.documents d ON d.id = dc.document_id
    WHERE dc.tsv @@ tsq
      AND (filter_source_id IS NULL OR d.source_id = filter_source_id)
      AND (filter_document_ids IS NULL OR dc.document_id = ANY(filter_document_ids))
    ORDER BY keyword_score DESC, dc.chunk_index ASC
    LIMIT GREATEST(match_count, 1);
END;
$$;

-- 3. Hybrid Search with SQL Reciprocal Rank Fusion (RRF)
CREATE OR REPLACE FUNCTION public.search_chunks_hybrid(
    query_text text,
    query_embedding extensions.vector(384),
    match_count integer DEFAULT 10,
    rrf_k integer DEFAULT 60,
    filter_source_id text DEFAULT NULL,
    filter_document_ids uuid[] DEFAULT NULL
)
RETURNS TABLE (
    chunk_id uuid,
    document_id uuid,
    source_id text,
    external_id text,
    title text,
    chunk_index integer,
    content text,
    metadata jsonb,
    dense_score double precision,
    keyword_score double precision,
    rrf_score double precision
)
LANGUAGE sql
STABLE
SECURITY INVOKER
SET search_path = public, extensions, pg_temp
AS $$
    WITH params AS (
        SELECT
            GREATEST(match_count, 1) AS final_limit,
            GREATEST(match_count * 3, 30) AS pool_limit,
            GREATEST(rrf_k, 1) AS k_val
    ),
    dense_pool AS (
        SELECT
            d_res.*,
            ROW_NUMBER() OVER (ORDER BY d_res.dense_score DESC, d_res.chunk_id ASC) AS dense_rank
        FROM public.search_chunks_dense(
            query_embedding,
            (SELECT pool_limit FROM params),
            filter_source_id,
            filter_document_ids
        ) AS d_res
    ),
    keyword_pool AS (
        SELECT
            k_res.*,
            ROW_NUMBER() OVER (ORDER BY k_res.keyword_score DESC, k_res.chunk_id ASC) AS keyword_rank
        FROM public.search_chunks_keyword(
            query_text,
            (SELECT pool_limit FROM params),
            filter_source_id,
            filter_document_ids
        ) AS k_res
    )
    SELECT
        COALESCE(dp.chunk_id, kp.chunk_id) AS chunk_id,
        COALESCE(dp.document_id, kp.document_id) AS document_id,
        COALESCE(dp.source_id, kp.source_id) AS source_id,
        COALESCE(dp.external_id, kp.external_id) AS external_id,
        COALESCE(dp.title, kp.title) AS title,
        COALESCE(dp.chunk_index, kp.chunk_index) AS chunk_index,
        COALESCE(dp.content, kp.content) AS content,
        COALESCE(dp.metadata, kp.metadata) AS metadata,
        COALESCE(dp.dense_score, 0.0)::double precision AS dense_score,
        COALESCE(kp.keyword_score, 0.0)::double precision AS keyword_score,
        (
            COALESCE(1.0 / ((SELECT k_val FROM params) + dp.dense_rank), 0.0)
            + COALESCE(1.0 / ((SELECT k_val FROM params) + kp.keyword_rank), 0.0)
        )::double precision AS rrf_score
    FROM dense_pool dp
    FULL OUTER JOIN keyword_pool kp ON dp.chunk_id = kp.chunk_id
    ORDER BY rrf_score DESC, dense_score DESC, keyword_score DESC, chunk_id ASC
    LIMIT (SELECT final_limit FROM params);
$$;

-- 4. Grant execution to authenticated role (RLS still enforced via SECURITY INVOKER)
GRANT EXECUTE ON FUNCTION public.search_chunks_dense(extensions.vector(384), integer, text, uuid[]) TO authenticated;
GRANT EXECUTE ON FUNCTION public.search_chunks_keyword(text, integer, text, uuid[]) TO authenticated;
GRANT EXECUTE ON FUNCTION public.search_chunks_hybrid(text, extensions.vector(384), integer, integer, text, uuid[]) TO authenticated;
