-- Every file seen in the bucket, its state, and which version of it may be
-- searched. The text itself is only in Qdrant.
-- Naming: plural snake_case tables, snake_case columns, *_at for timestamps
-- (timestamptz, UTC), and named constraints: pk_, uq_, ck_.
CREATE TABLE documents (
    id            uuid        NOT NULL,
    object_key    text        NOT NULL,           -- where the file is in the bucket
    status        text        NOT NULL,
    status_reason text,                           -- why it is refused; never holds the data found
    etag          text        NOT NULL,           -- the content last processed
    live_version  uuid,                           -- NULL: nothing of it may be found
    passage_count integer     NOT NULL DEFAULT 0, -- of the live version
    created_at    timestamptz NOT NULL DEFAULT now(),
    updated_at    timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT pk_documents PRIMARY KEY (id),
    CONSTRAINT uq_documents_object_key UNIQUE (object_key), -- also the lookup index for a message
    CONSTRAINT ck_documents_status CHECK (status IN ('processing', 'ready', 'refused', 'failed', 'deleted')),
    CONSTRAINT ck_documents_live CHECK (live_version IS NULL OR status IN ('processing', 'ready', 'failed'))
);
