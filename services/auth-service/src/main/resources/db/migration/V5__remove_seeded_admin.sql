-- Earlier versions of V1 seeded an ADMIN account whose password was published in this repository.
-- Remove it; its roles, refresh tokens and settings are removed by ON DELETE CASCADE.
-- Create the first administrator with BOOTSTRAP_ADMIN_EMAIL / BOOTSTRAP_ADMIN_PASSWORD instead.
DELETE FROM users WHERE id = 'a0000000-0000-0000-0000-000000000001';
