package com.otterworks.auth.migration;

import static org.assertj.core.api.Assertions.*;

import com.otterworks.auth.config.SeededAdminChecksumCallback;
import java.sql.Connection;
import java.sql.DriverManager;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import org.flywaydb.core.Flyway;
import org.flywaydb.core.api.MigrationInfo;
import org.flywaydb.core.api.MigrationVersion;
import org.flywaydb.core.api.exception.FlywayValidateException;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;

/** Runs the real Flyway migrations on PostgreSQL. */
@Testcontainers(disabledWithoutDocker = true)
class SeededAdminMigrationTest {

  private static final String SEEDED_ADMIN_ID = "a0000000-0000-0000-0000-000000000001";
  private static final String SEEDED_ADMIN_EMAIL = "admin@otterworks.dev";
  // Salt of the hash the old V1 published; the tail is filler, not a real hash.
  private static final String SEEDED_HASH = "$2a$10$N9qo8uLOickgx2ZMRZoMye" + "x".repeat(31);

  @Container
  static final PostgreSQLContainer<?> POSTGRES = new PostgreSQLContainer<>("postgres:15");

  @BeforeEach
  void resetSchema() throws SQLException {
    exec("DROP SCHEMA public CASCADE", "CREATE SCHEMA public");
  }

  @Test
  void freshDatabase_containsNoUsersAndNoAdmin() throws SQLException {
    flyway(null).migrate();

    assertThat(string("SELECT count(*) FROM users")).isEqualTo("0");
    assertThat(string("SELECT count(*) FROM user_roles WHERE role = 'ADMIN'")).isEqualTo("0");
  }

  @ParameterizedTest
  @ValueSource(ints = {730726227, -1077113232})
  void databaseMigratedBySeedingV1_hasSeededAdminNeutralized(int seedingV1Checksum)
      throws SQLException {
    flyway("4").migrate();
    insertUser(SEEDED_ADMIN_ID, SEEDED_ADMIN_EMAIL, SEEDED_HASH, "ADMIN", "USER");
    insertUser("b0000000-0000-0000-0000-000000000002", "alice@example.com", "keep", "USER");
    exec(
        "INSERT INTO refresh_tokens (user_id, token_id, expires_at) VALUES ('"
            + SEEDED_ADMIN_ID
            + "', 'seeded-jti', NOW() + INTERVAL '30 days')",
        "INSERT INTO refresh_tokens (user_id, token_id, expires_at) VALUES"
            + " ('b0000000-0000-0000-0000-000000000002', 'alice-jti', NOW() + INTERVAL '30 days')",
        "UPDATE flyway_schema_history SET checksum = "
            + seedingV1Checksum
            + " WHERE version = '1'");

    flyway(null).migrate();

    String hash = string("SELECT password_hash FROM users WHERE id = '" + SEEDED_ADMIN_ID + "'");
    assertThat(hash).doesNotStartWith("$2a$10$N9qo8uLOickgx2ZMRZoMye");
    assertThat(hash).doesNotStartWith("$2");
    assertThat(
            string(
                ("SELECT count(*) FROM user_roles WHERE role = 'ADMIN' AND user_id = '"
                    + SEEDED_ADMIN_ID
                    + "'")))
        .isEqualTo("0");
    assertThat(string("SELECT revoked::text FROM refresh_tokens WHERE token_id = 'seeded-jti'"))
        .isEqualTo("true");
    assertThat(string("SELECT revoked::text FROM refresh_tokens WHERE token_id = 'alice-jti'"))
        .isEqualTo("false");
    assertThat(string("SELECT password_hash FROM users WHERE email = 'alice@example.com'"))
        .isEqualTo("keep");
    flyway(null).validate();
  }

  @Test
  void seededAdminWithChangedPassword_isRetiredToo() throws SQLException {
    flyway("4").migrate();
    insertUser(SEEDED_ADMIN_ID, SEEDED_ADMIN_EMAIL, "$2a$12$changedAfterSeeding", "ADMIN", "USER");

    flyway(null).migrate();

    assertThat(string("SELECT password_hash FROM users WHERE id = '" + SEEDED_ADMIN_ID + "'"))
        .isEqualTo("!disabled-published-seed-credential");
    assertThat(string("SELECT count(*) FROM user_roles WHERE role = 'ADMIN'")).isEqualTo("0");
  }

  @Test
  void unknownV1ChecksumMismatch_stillFailsValidation() throws SQLException {
    flyway("4").migrate();
    exec("UPDATE flyway_schema_history SET checksum = 12345 WHERE version = '1'");

    assertThatThrownBy(() -> flyway(null).migrate()).isInstanceOf(FlywayValidateException.class);
  }

  @Test
  void callbackChecksum_matchesCurrentV1() {
    MigrationInfo v1 = flyway(null).info().all()[0];

    assertThat(v1.getVersion()).isEqualTo(MigrationVersion.fromVersion("1"));
    assertThat(v1.getChecksum()).isEqualTo(SeededAdminChecksumCallback.CURRENT_V1_CHECKSUM);
  }

  private static Flyway flyway(String target) {
    var config =
        Flyway.configure()
            .dataSource(POSTGRES.getJdbcUrl(), POSTGRES.getUsername(), POSTGRES.getPassword())
            .locations("classpath:db/migration")
            .baselineOnMigrate(true)
            .baselineVersion("0")
            .callbacks(new SeededAdminChecksumCallback());
    if (target != null) {
      config.target(target);
    }
    return config.load();
  }

  private static void insertUser(String id, String email, String hash, String... roles)
      throws SQLException {
    exec(
        "INSERT INTO users (id, email, password_hash, display_name) VALUES ('%s', '%s', '%s', 'U')"
            .formatted(id, email, hash));
    for (String role : roles) {
      exec("INSERT INTO user_roles (user_id, role) VALUES ('%s', '%s')".formatted(id, role));
    }
  }

  private static void exec(String... sql) throws SQLException {
    try (Connection c =
            DriverManager.getConnection(
                POSTGRES.getJdbcUrl(), POSTGRES.getUsername(), POSTGRES.getPassword());
        Statement s = c.createStatement()) {
      for (String statement : sql) {
        s.execute(statement);
      }
    }
  }

  private static String string(String sql) throws SQLException {
    try (Connection c =
            DriverManager.getConnection(
                POSTGRES.getJdbcUrl(), POSTGRES.getUsername(), POSTGRES.getPassword());
        Statement s = c.createStatement();
        ResultSet rs = s.executeQuery(sql)) {
      assertThat(rs.next()).isTrue();
      return rs.getString(1);
    }
  }
}
