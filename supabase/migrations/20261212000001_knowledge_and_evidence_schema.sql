-- Migration: 20261212000001_knowledge_and_evidence_schema.sql
-- Description: Phase 2 (M2.1) Knowledge & Evidence schema tables, pgvector HNSW, full-text GIN, B-tree indexes, and Row-Level Security (RLS) policies.

-- 1. Ensure pgvector extension is installed in the extensions schema
CREATE EXTENSION IF NOT EXISTS "vector" WITH SCHEMA "extensions";

-- 2. Create Knowledge & Evidence Tables in public schema

-- 2a. documents
CREATE TABLE IF NOT EXISTS public.documents (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL DEFAULT auth.uid() REFERENCES auth.users(id) ON DELETE CASCADE,
    source_id TEXT NOT NULL DEFAULT 'local_upload',
    external_id TEXT NOT NULL,
    title TEXT NOT NULL,
    mime_type TEXT NOT NULL DEFAULT 'text/plain',
    content_hash TEXT NOT NULL,
    storage_path TEXT,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_documents_user_source_external UNIQUE (user_id, source_id, external_id)
);

-- 2b. document_chunks
CREATE TABLE IF NOT EXISTS public.document_chunks (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    document_id UUID NOT NULL REFERENCES public.documents(id) ON DELETE CASCADE,
    user_id UUID NOT NULL DEFAULT auth.uid() REFERENCES auth.users(id) ON DELETE CASCADE,
    chunk_index INTEGER NOT NULL CHECK (chunk_index >= 0),
    content TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    token_count INTEGER NOT NULL DEFAULT 0,
    embedding extensions.vector(384),
    embedding_model TEXT NOT NULL,
    tsv tsvector GENERATED ALWAYS AS (to_tsvector('english', coalesce(content, ''))) STORED,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CONSTRAINT uq_document_chunks_doc_hash UNIQUE (document_id, content_hash),
    CONSTRAINT uq_document_chunks_doc_index UNIQUE (document_id, chunk_index)
);

-- 2c. retrieved_items (append-only)
CREATE TABLE IF NOT EXISTS public.retrieved_items (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL DEFAULT auth.uid() REFERENCES auth.users(id) ON DELETE CASCADE,
    run_id UUID REFERENCES public.runs(id) ON DELETE CASCADE,
    chunk_id UUID REFERENCES public.document_chunks(id) ON DELETE SET NULL,
    source_type TEXT NOT NULL,
    external_id TEXT NOT NULL,
    source_url TEXT,
    title TEXT NOT NULL,
    content TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    source_updated_at TIMESTAMPTZ,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
    deleted_at TIMESTAMPTZ
);

-- 2d. evidence_links (append-only)
CREATE TABLE IF NOT EXISTS public.evidence_links (
    id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id UUID NOT NULL DEFAULT auth.uid() REFERENCES auth.users(id) ON DELETE CASCADE,
    message_id UUID NOT NULL REFERENCES public.messages(id) ON DELETE CASCADE,
    retrieved_item_id UUID NOT NULL REFERENCES public.retrieved_items(id) ON DELETE CASCADE,
    citation_number INTEGER NOT NULL CHECK (citation_number >= 1),
    claim_text TEXT,
    support_score DOUBLE PRECISION,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 3. Indexes (B-Tree, HNSW, GIN)
CREATE INDEX IF NOT EXISTS idx_documents_user_created
    ON public.documents (user_id, created_at DESC);

CREATE INDEX IF NOT EXISTS idx_document_chunks_embedding_hnsw
    ON public.document_chunks USING hnsw (embedding extensions.vector_cosine_ops);

CREATE INDEX IF NOT EXISTS idx_document_chunks_tsv_gin
    ON public.document_chunks USING gin (tsv);

CREATE INDEX IF NOT EXISTS idx_document_chunks_user_document
    ON public.document_chunks (user_id, document_id);

CREATE INDEX IF NOT EXISTS idx_retrieved_items_user_fetched
    ON public.retrieved_items (user_id, fetched_at DESC);

CREATE INDEX IF NOT EXISTS idx_retrieved_items_run_id
    ON public.retrieved_items (run_id)
    WHERE run_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_retrieved_items_chunk_id
    ON public.retrieved_items (chunk_id)
    WHERE chunk_id IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_evidence_links_user_message_citation
    ON public.evidence_links (user_id, message_id, citation_number ASC);

CREATE INDEX IF NOT EXISTS idx_evidence_links_retrieved_item
    ON public.evidence_links (retrieved_item_id);

-- 4. Enable Row-Level Security (RLS) on ALL 4 tables
ALTER TABLE public.documents ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.document_chunks ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.retrieved_items ENABLE ROW LEVEL SECURITY;
ALTER TABLE public.evidence_links ENABLE ROW LEVEL SECURITY;

-- 5. RLS Policies

-- 5a. documents policies (full CRUD for owner)
CREATE POLICY "documents_select_own"
    ON public.documents FOR SELECT
    TO authenticated
    USING ((SELECT auth.uid()) = user_id);

CREATE POLICY "documents_insert_own"
    ON public.documents FOR INSERT
    TO authenticated
    WITH CHECK ((SELECT auth.uid()) = user_id);

CREATE POLICY "documents_update_own"
    ON public.documents FOR UPDATE
    TO authenticated
    USING ((SELECT auth.uid()) = user_id)
    WITH CHECK ((SELECT auth.uid()) = user_id);

CREATE POLICY "documents_delete_own"
    ON public.documents FOR DELETE
    TO authenticated
    USING ((SELECT auth.uid()) = user_id);

-- 5b. document_chunks policies (full CRUD for owner; cannot link to another user's document)
CREATE POLICY "document_chunks_select_own"
    ON public.document_chunks FOR SELECT
    TO authenticated
    USING ((SELECT auth.uid()) = user_id);

CREATE POLICY "document_chunks_insert_own"
    ON public.document_chunks FOR INSERT
    TO authenticated
    WITH CHECK (
        (SELECT auth.uid()) = user_id
        AND EXISTS (
            SELECT 1 FROM public.documents d
            WHERE d.id = document_id AND d.user_id = (SELECT auth.uid())
        )
    );

CREATE POLICY "document_chunks_update_own"
    ON public.document_chunks FOR UPDATE
    TO authenticated
    USING ((SELECT auth.uid()) = user_id)
    WITH CHECK (
        (SELECT auth.uid()) = user_id
        AND EXISTS (
            SELECT 1 FROM public.documents d
            WHERE d.id = document_id AND d.user_id = (SELECT auth.uid())
        )
    );

CREATE POLICY "document_chunks_delete_own"
    ON public.document_chunks FOR DELETE
    TO authenticated
    USING ((SELECT auth.uid()) = user_id);

-- 5c. retrieved_items policies (append-only: SELECT and INSERT ONLY)
CREATE POLICY "retrieved_items_select_own"
    ON public.retrieved_items FOR SELECT
    TO authenticated
    USING ((SELECT auth.uid()) = user_id);

CREATE POLICY "retrieved_items_insert_own"
    ON public.retrieved_items FOR INSERT
    TO authenticated
    WITH CHECK (
        (SELECT auth.uid()) = user_id
        AND (
            run_id IS NULL
            OR EXISTS (
                SELECT 1 FROM public.runs r
                WHERE r.id = run_id AND r.user_id = (SELECT auth.uid())
            )
        )
        AND (
            chunk_id IS NULL
            OR EXISTS (
                SELECT 1 FROM public.document_chunks dc
                WHERE dc.id = chunk_id AND dc.user_id = (SELECT auth.uid())
            )
        )
    );

-- 5d. evidence_links policies (append-only: SELECT and INSERT ONLY)
CREATE POLICY "evidence_links_select_own"
    ON public.evidence_links FOR SELECT
    TO authenticated
    USING ((SELECT auth.uid()) = user_id);

CREATE POLICY "evidence_links_insert_own"
    ON public.evidence_links FOR INSERT
    TO authenticated
    WITH CHECK (
        (SELECT auth.uid()) = user_id
        AND EXISTS (
            SELECT 1 FROM public.messages m
            WHERE m.id = message_id AND m.user_id = (SELECT auth.uid())
        )
        AND EXISTS (
            SELECT 1 FROM public.retrieved_items r
            WHERE r.id = retrieved_item_id AND r.user_id = (SELECT auth.uid())
        )
    );
