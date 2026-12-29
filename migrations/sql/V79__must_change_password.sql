-- V79: An account can be told to choose a new password before it does anything else.
-- Set on the admin account when a private-cloud server is created with a one-time password.
ALTER TABLE users ADD COLUMN IF NOT EXISTS must_change_password BOOLEAN NOT NULL DEFAULT FALSE;
