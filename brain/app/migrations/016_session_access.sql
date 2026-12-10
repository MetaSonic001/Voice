-- Customer-session capability (office changes): the brain stores only a SHA-256 hash of the session token it
-- hands out when a session is created; requests for that session must present the token. Only additions.
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS access_hash text;
