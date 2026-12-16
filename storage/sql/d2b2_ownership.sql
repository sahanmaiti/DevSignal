-- Owned application rows do not write shared job status.
-- Personal rows (user_id IS NULL) keep the legacy mirror.

CREATE OR REPLACE FUNCTION sync_application_to_jobs()
RETURNS TRIGGER AS $$
DECLARE
    v_response_status  TEXT;
    v_interview_stage  TEXT;
BEGIN
    IF NEW.user_id IS NOT NULL THEN
        RETURN NEW;
    END IF;

    CASE NEW.stage

        WHEN 'replied' THEN
            v_response_status := 'Replied';
            v_interview_stage := '';

        WHEN 'interview' THEN
            v_response_status := 'Replied';
            v_interview_stage := 'Technical';

        WHEN 'offer' THEN
            v_response_status := 'Replied';
            v_interview_stage := 'Offer';

        WHEN 'rejected' THEN
            v_response_status := 'Rejected';
            v_interview_stage := 'Rejected';

        ELSE
            v_response_status := 'No response';
            v_interview_stage := '';

    END CASE;

    UPDATE jobs
    SET
        applied = TRUE,
        response_status = v_response_status,
        interview_stage = v_interview_stage
    WHERE id = NEW.job_id;

    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE VIEW application_ownership_quarantine AS
SELECT id, job_id, stage, notes
FROM applications
WHERE user_id IS NULL;
