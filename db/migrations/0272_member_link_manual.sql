CREATE TABLE fd.member_link_manual (
    id          bigint      GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    a_user_id   text        NOT NULL,
    b_user_id   text        NOT NULL,
    added_by    text        NOT NULL,
    added_at    timestamptz NOT NULL DEFAULT now(),
    note        text,
    CONSTRAINT member_link_manual_one_per_pair UNIQUE (a_user_id, b_user_id),
    CONSTRAINT member_link_manual_ordered CHECK (a_user_id < b_user_id),
    CONSTRAINT member_link_manual_added_by_present CHECK (btrim(added_by) <> ''),
    CONSTRAINT member_link_manual_note_present CHECK (note IS NULL OR btrim(note) <> '')
);

CREATE INDEX member_link_manual_b_idx ON fd.member_link_manual (b_user_id);
