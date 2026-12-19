ALTER TABLE jobs
    ADD COLUMN score_method TEXT,
    ADD COLUMN score_model TEXT,
    ADD COLUMN score_rules_version TEXT,
    ADD COLUMN score_input_hash TEXT,
    ADD COLUMN score_explanation TEXT,
    ADD COLUMN draft_text TEXT,
    ADD COLUMN draft_status TEXT;

ALTER TABLE jobs
    ADD CONSTRAINT jobs_score_method_check
    CHECK (
        score_method IS NULL
        OR score_method IN (
            'heuristic',
            'model',
            'invalid_output',
            'provider_error'
        )
    );

ALTER TABLE jobs
    ADD CONSTRAINT jobs_draft_status_check
    CHECK (
        draft_status IS NULL
        OR draft_status IN ('absent', 'reviewable')
    );
