-- Earlier releases of V1 seeded an ADMIN account (id a0000000-0000-0000-0000-000000000001)
-- whose password hash was published in this repository. Neutralize it on databases that
-- still carry that hash: strip ADMIN, revoke its refresh tokens, and replace the hash with
-- a value BCrypt can never match. Accounts whose password an operator already rotated are
-- left alone. The first administrator is now created by AdminBootstrap from
-- BOOTSTRAP_ADMIN_EMAIL / BOOTSTRAP_ADMIN_PASSWORD.

DELETE FROM user_roles
WHERE role = 'ADMIN'
  AND user_id IN (
    SELECT id FROM users
    WHERE id = 'a0000000-0000-0000-0000-000000000001'
      AND password_hash LIKE '$2a$10$N9qo8uLOickgx2ZMRZoMye%'
  );

UPDATE refresh_tokens
SET revoked = true
WHERE user_id IN (
    SELECT id FROM users
    WHERE id = 'a0000000-0000-0000-0000-000000000001'
      AND password_hash LIKE '$2a$10$N9qo8uLOickgx2ZMRZoMye%'
  );

UPDATE users
SET password_hash = '!disabled-published-seed-credential',
    updated_at = NOW()
WHERE id = 'a0000000-0000-0000-0000-000000000001'
  AND password_hash LIKE '$2a$10$N9qo8uLOickgx2ZMRZoMye%';
