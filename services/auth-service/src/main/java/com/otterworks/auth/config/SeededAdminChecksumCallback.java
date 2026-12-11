package com.otterworks.auth.config;

import java.sql.Connection;
import java.sql.PreparedStatement;
import java.sql.ResultSet;
import java.sql.SQLException;
import java.util.Set;
import org.flywaydb.core.api.FlywayException;
import org.flywaydb.core.api.callback.Callback;
import org.flywaydb.core.api.callback.Context;
import org.flywaydb.core.api.callback.Event;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Component;

/**
 * V1 used to seed an ADMIN account with a published credential. Removing that seed changed V1's
 * checksum, so databases migrated by the old V1 would fail Flyway validation. Before validation,
 * this realigns the recorded V1 checksum only when it is one of the known seeding releases; any
 * other mismatch still fails. V5 then neutralizes the seeded account.
 */
@Component
public class SeededAdminChecksumCallback implements Callback {

  public static final int CURRENT_V1_CHECKSUM = -1338442054;
  static final Set<Integer> SEEDING_V1_CHECKSUMS = Set.of(730726227, -1077113232);

  private static final Logger log = LoggerFactory.getLogger(SeededAdminChecksumCallback.class);

  @Override
  public boolean supports(Event event, Context context) {
    return event == Event.BEFORE_VALIDATE;
  }

  @Override
  public boolean canHandleInTransaction(Event event, Context context) {
    return true;
  }

  @Override
  public void handle(Event event, Context context) {
    Connection connection = context.getConnection();
    String table = context.getConfiguration().getTable();
    try {
      String schema = context.getConfiguration().getDefaultSchema();
      if (schema == null) {
        schema = connection.getSchema();
      }
      try (ResultSet tables =
          connection.getMetaData().getTables(connection.getCatalog(), schema, table, null)) {
        if (!tables.next()) {
          return;
        }
      }
      String sql =
          "UPDATE \"%s\".\"%s\" SET checksum = ? WHERE version = '1' AND checksum IN (?, ?)"
              .formatted(schema, table);
      try (PreparedStatement update = connection.prepareStatement(sql)) {
        update.setInt(1, CURRENT_V1_CHECKSUM);
        int i = 2;
        for (int legacy : SEEDING_V1_CHECKSUMS) {
          update.setInt(i++, legacy);
        }
        if (update.executeUpdate() > 0) {
          log.warn("Realigned V1 checksum after removal of the seeded admin account");
        }
      }
    } catch (SQLException e) {
      throw new FlywayException("Failed to realign V1 checksum", e);
    }
  }

  @Override
  public String getCallbackName() {
    return "seeded-admin-checksum";
  }
}
