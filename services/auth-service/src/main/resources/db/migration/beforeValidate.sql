-- V1 no longer seeds an administrator. Databases migrated with an earlier seeding V1 recorded its
-- checksum; accept those exact checksums so they validate and V5 removes the seeded account.
DO $$
BEGIN
    IF to_regclass('flyway_schema_history') IS NOT NULL THEN
        UPDATE flyway_schema_history
        SET checksum = -1338442054
        WHERE version = '1' AND checksum IN (730726227, -1077113232);
    END IF;
END
$$;
