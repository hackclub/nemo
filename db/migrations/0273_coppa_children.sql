INSERT INTO fd.infraction_categories (key, label, position)
VALUES ('under_13', 'Under 13', (SELECT coalesce(max(position), 0) + 1 FROM fd.infraction_categories))
ON CONFLICT (key) DO NOTHING;

CREATE TABLE fd.coppa_children (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    case_id bigint NOT NULL REFERENCES fd.cases(id) ON DELETE CASCADE,
    subject_id text NOT NULL,
    guard_id bigint REFERENCES fd.member_guards(id) ON DELETE SET NULL,
    queued_by text NOT NULL,
    queued_at timestamptz NOT NULL DEFAULT now(),
    coppabot_id text,
    coppabot_status text,
    admin_url text,
    consent_email_sent boolean,
    created_in_coppabot_at timestamptz,
    scheduled_for timestamptz,
    scheduled_sent_at timestamptz,
    schedule_cancel_sent_at timestamptz,
    schedule_cancel_error text,
    deactivated_at timestamptz,
    deactivated_sent_at timestamptz,
    attempts integer NOT NULL DEFAULT 0,
    last_error text,
    next_attempt_at timestamptz NOT NULL DEFAULT now(),
    gave_up_at timestamptz,
    updated_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT coppa_children_subject_present CHECK (btrim(subject_id) <> ''),
    CONSTRAINT coppa_children_admin_url_web CHECK (admin_url IS NULL OR admin_url ~ '^https?://')
);

CREATE UNIQUE INDEX coppa_children_one_per_case_subject ON fd.coppa_children (case_id, subject_id);

CREATE INDEX coppa_children_waiting ON fd.coppa_children (next_attempt_at)
    WHERE gave_up_at IS NULL;

CREATE FUNCTION fd.coppa_child_changed() RETURNS trigger AS $$
BEGIN
    PERFORM pg_notify('fd_coppa_child', NEW.id::text);
    RETURN NULL;
END;
$$ LANGUAGE plpgsql;

CREATE TRIGGER coppa_children_queued
    AFTER INSERT OR UPDATE OF deactivated_at, next_attempt_at ON fd.coppa_children
    FOR EACH ROW EXECUTE FUNCTION fd.coppa_child_changed();
