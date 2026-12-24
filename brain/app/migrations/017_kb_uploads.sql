-- /kb takes whole folders and ZIPs (ADR 0047): uploads and what became of each file, passages waiting for their vector,
-- page furniture (lines a website repeats on many pages), and ready-made vectors.

CREATE TABLE kb_uploads (
    id          uuid PRIMARY KEY,
    name        text NOT NULL,
    status      text NOT NULL DEFAULT 'receiving' CHECK (status IN ('receiving', 'checking', 'decide', 'adding', 'started', 'failed', 'discarded')),
    error       text,
    report      jsonb NOT NULL DEFAULT '{}',
    review_first boolean NOT NULL DEFAULT false,  -- true: ready documents wait for "Put live" instead of being used at once
    created_at  timestamptz NOT NULL DEFAULT now(),
    finished_at timestamptz
);

-- One row per file, so nothing disappears silently. After the check: ready / same / skipped / unsupported / failed / opened (an
-- archive); after the start: added / updated / left_out. `plan` is what the check found; `decision` is a person's: use /
-- separate (beside the document of the same name) / leave. Files with a question can't start without one.
CREATE TABLE kb_upload_files (
    id          uuid PRIMARY KEY,
    upload_id   uuid NOT NULL REFERENCES kb_uploads (id) ON DELETE CASCADE,
    path        text NOT NULL,
    size_bytes  bigint NOT NULL,
    storage_key text NOT NULL,
    status      text NOT NULL DEFAULT 'waiting',
    reason      text,
    plan        jsonb NOT NULL DEFAULT '{}',
    decision    text CHECK (decision IN ('use', 'separate', 'leave')),
    as_is       boolean NOT NULL DEFAULT false,  -- a person asked for the text without any cleaning
    document_id uuid REFERENCES documents (id) ON DELETE SET NULL,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX kb_upload_files_upload ON kb_upload_files (upload_id, status);

-- Lines many files of one website (or folder) repeat. `home` is the one file that keeps the line.
CREATE TABLE kb_furniture (
    site  text NOT NULL,
    line  text NOT NULL,
    home  text NOT NULL,
    files int NOT NULL,
    PRIMARY KEY (site, line)
);

-- Vectors made on another machine, found by the hash of the text they were made from.
CREATE TABLE kb_vectors (
    text_hash text NOT NULL,
    model     text NOT NULL,
    embedding real[] NOT NULL,
    PRIMARY KEY (text_hash, model)
);

ALTER TABLE jobs ADD COLUMN upload_id uuid REFERENCES kb_uploads (id) ON DELETE CASCADE;
ALTER TABLE jobs ADD COLUMN priority int NOT NULL DEFAULT 5;

-- Where a document came from (web address, or path inside the folder): the same place again is a new version.
ALTER TABLE documents ADD COLUMN source text;
CREATE INDEX documents_source ON documents (source) WHERE source IS NOT NULL;

ALTER TABLE document_versions ADD COLUMN priority int NOT NULL DEFAULT 5;
ALTER TABLE document_versions ADD COLUMN upload_id uuid REFERENCES kb_uploads (id) ON DELETE SET NULL;
ALTER TABLE document_versions ADD COLUMN text_sha text;  -- the text without its header lines ("Crawled: ..." changes on every crawl)
ALTER TABLE document_versions DROP CONSTRAINT document_versions_status_check;
ALTER TABLE document_versions ADD CONSTRAINT document_versions_status_check
    CHECK (status IN ('queued', 'processing', 'indexed', 'failed', 'superseded', 'ready'));

-- pending = made by the processing that is running now; swapped in when every one of the version has its vector.
ALTER TABLE chunks ADD COLUMN pending boolean NOT NULL DEFAULT false;
ALTER TABLE chunks ADD COLUMN embed_hash text;
UPDATE chunks SET embed_hash = encode(sha256(convert_to(section_path || E'\n' || text, 'UTF8')), 'hex');
CREATE INDEX chunks_pending ON chunks (version_id) WHERE pending;
CREATE INDEX chunks_embed_hash ON chunks (embed_hash);
