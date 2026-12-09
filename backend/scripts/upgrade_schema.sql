-- Optional: the app does this by itself at startup (app/db/migrations.py).
-- Run it manually in pgAdmin (Query Tool on the techpulse database) if you prefer.
ALTER TABLE articles ADD COLUMN IF NOT EXISTS retry_count INTEGER NOT NULL DEFAULT 0;
ALTER TABLE articles ADD COLUMN IF NOT EXISTS next_retry_at TIMESTAMP WITH TIME ZONE;
