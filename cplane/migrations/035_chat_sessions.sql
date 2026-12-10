-- Expand only: previous images retain their chat columns and writer statements.
CREATE TABLE cplane_chat_sessions (
    id bigserial PRIMARY KEY,
    chat bigint NOT NULL REFERENCES cplane_sessions(id),
    opened_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    closed_at timestamptz,
    reason text CHECK (reason IN ('owner', 'failed', 'workspace', 'settings', 'handbook', 'quiet')),
    note text,
    message bigint,
    close_requested boolean NOT NULL DEFAULT false,
    CHECK ((closed_at IS NOT NULL) = (reason IS NOT NULL)),
    CHECK ((closed_at IS NOT NULL) = (note IS NOT NULL))
);
CREATE UNIQUE INDEX cplane_one_open_chat_session ON cplane_chat_sessions(chat) WHERE closed_at IS NULL;

INSERT INTO cplane_chat_sessions (chat, opened_at)
SELECT s.id, COALESCE(
    (SELECT max(m.time) FROM cplane_session_messages m WHERE m.session = s.id
        AND m.text IN ('New session started', 'Earlier tool context was reset.')),
    (SELECT min(m.time) FROM cplane_session_messages m WHERE m.session = s.id),
    clock_timestamp())
FROM cplane_sessions s WHERE NOT s.archived AND s.cli_session_id IS NOT NULL;

UPDATE cplane_sessions SET state = 'idle', cli_session_id = NULL, tool_sessions = '{}'::jsonb
WHERE state = 'failed';
