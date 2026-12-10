ALTER TABLE cplane_sessions ADD COLUMN automatic boolean NOT NULL DEFAULT true;
-- Reply origin is unknown for old writers and old replies; do not infer it.
ALTER TABLE cplane_session_messages ADD COLUMN reply_automatic boolean;
