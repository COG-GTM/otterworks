package com.otterworks.auth.migration;

import static org.assertj.core.api.Assertions.assertThat;

import java.sql.Connection;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.sql.Statement;
import java.util.UUID;
import javax.sql.DataSource;
import org.flywaydb.core.Flyway;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.params.ParameterizedTest;
import org.junit.jupiter.params.provider.ValueSource;
import org.springframework.jdbc.datasource.DriverManagerDataSource;
import org.testcontainers.containers.PostgreSQLContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;

/** Runs the real Flyway migrations on PostgreSQL and checks that no administrator is seeded. */
@Testcontainers
class SeededAdminMigrationTest {

  @Container
  private static final PostgreSQLContainer<?> POSTGRES =
      new PostgreSQLContainer<>("postgres:15-alpine");

  private static final String SEEDED_ADMIN_ID = "a0000000-0000-0000-0000-000000000001";
  private static final String SEEDED_ADMIN_EMAIL = "admin@otterworks.dev";

  private DataSource dataSource;

  @BeforeEach
  void setUp() throws SQLException {
    String database = "migration_" + UUID.randomUUID().toString().replace("-", "");
    dataSource =
        new DriverManagerDataSource(
            POSTGRES.getJdbcUrl(), POSTGRES.getUsername(), POSTGRES.getPassword());
    execute("CREATE DATABASE " + database);
    dataSource =
        new DriverManagerDataSource(
            POSTGRES.getJdbcUrl().replace("/" + POSTGRES.getDatabaseName(), "/" + database),
            POSTGRES.getUsername(),
            POSTGRES.getPassword());
  }

  @Test
  void freshDatabase_firstMigrationSeedsNoUsers() throws SQLException {
    flyway("1").migrate();

    assertThat(count("SELECT COUNT(*) FROM users")).isZero();
    assertThat(count("SELECT COUNT(*) FROM user_roles")).isZero();
  }

  @Test
  void freshDatabase_allMigrationsLeaveNoAdministrator() throws SQLException {
    flyway(null).migrate();

    assertThat(count("SELECT COUNT(*) FROM users")).isZero();
    assertThat(count("SELECT COUNT(*) FROM user_roles WHERE role = 'ADMIN'")).isZero();
  }

  // Flyway checksums of the V1 revisions that seeded the administrator.
  @ParameterizedTest
  @ValueSource(ints = {730726227, -1077113232})
  void existingDatabase_seededAdminIsRemovedWithItsRolesAndTokens(int seedingV1Checksum)
      throws SQLException {
    flyway("4").migrate();
    insertUser(SEEDED_ADMIN_ID, SEEDED_ADMIN_EMAIL);
    execute("INSERT INTO user_roles (user_id, role) VALUES ('" + SEEDED_ADMIN_ID + "', 'ADMIN')");
    execute(
        "INSERT INTO refresh_tokens (user_id, token_id, expires_at) VALUES ('"
            + SEEDED_ADMIN_ID
            + "', 'seeded-admin-jti', NOW())");
    String otherUserId = UUID.randomUUID().toString();
    insertUser(otherUserId, "someone@example.com");
    execute(
        "UPDATE flyway_schema_history SET checksum = "
            + seedingV1Checksum
            + " WHERE version = '1'");

    flyway(null).migrate();

    assertThat(count("SELECT COUNT(*) FROM users WHERE email = '" + SEEDED_ADMIN_EMAIL + "'"))
        .isZero();
    assertThat(count("SELECT COUNT(*) FROM user_roles WHERE user_id = '" + SEEDED_ADMIN_ID + "'"))
        .isZero();
    assertThat(count("SELECT COUNT(*) FROM refresh_tokens WHERE token_id = 'seeded-admin-jti'"))
        .isZero();
    assertThat(count("SELECT COUNT(*) FROM users WHERE id = '" + otherUserId + "'")).isOne();
  }

  private Flyway flyway(String target) {
    var config =
        Flyway.configure()
            .dataSource(dataSource)
            .locations("classpath:db/migration")
            .cleanDisabled(true);
    if (target != null) {
      config.target(target);
    }
    return config.load();
  }

  private void insertUser(String id, String email) throws SQLException {
    execute(
        "INSERT INTO users (id, email, password_hash, display_name) VALUES ('"
            + id
            + "', '"
            + email
            + "', 'not-a-real-hash', 'Someone')");
  }

  private void execute(String sql) throws SQLException {
    try (Connection c = dataSource.getConnection();
        Statement s = c.createStatement()) {
      s.execute(sql);
    }
  }

  private long count(String sql) throws SQLException {
    try (Connection c = dataSource.getConnection();
        Statement s = c.createStatement();
        ResultSet rs = s.executeQuery(sql)) {
      rs.next();
      return rs.getLong(1);
    }
  }
}
