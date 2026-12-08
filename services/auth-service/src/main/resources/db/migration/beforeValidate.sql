-- V1 no longer seeds an administrator. Databases migrated with the old V1 recorded its checksum;
-- accept that exact checksum so they validate and V5 removes the seeded account.
DO $$
BEGIN
    IF to_regclass('flyway_schema_history') IS NOT NULL THEN
        UPDATE flyway_schema_history
        SET checksum = -1338442054
        WHERE version = '1' AND checksum = -1077113232;
    END IF;
END
$$;
