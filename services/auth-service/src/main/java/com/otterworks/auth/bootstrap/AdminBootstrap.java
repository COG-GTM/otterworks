package com.otterworks.auth.bootstrap;

import com.otterworks.auth.dto.LoginRequest;
import com.otterworks.auth.entity.User;
import com.otterworks.auth.repository.UserRepository;
import jakarta.validation.Validator;
import java.util.Set;
import lombok.extern.slf4j.Slf4j;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;

/**
 * Creates the first administrator from operator-provided credentials. Runs only while no ADMIN
 * exists, never promotes an existing account, and never ships a default password.
 */
@Slf4j
@Component
public class AdminBootstrap implements ApplicationRunner {

  static final int MIN_PASSWORD_LENGTH = 12;

  private final UserRepository userRepository;
  private final PasswordEncoder passwordEncoder;
  private final Validator validator;
  private final String email;
  private final String password;

  public AdminBootstrap(
      UserRepository userRepository,
      PasswordEncoder passwordEncoder,
      Validator validator,
      @Value("${otterworks.bootstrap-admin.email:}") String email,
      @Value("${otterworks.bootstrap-admin.password:}") String password) {
    this.userRepository = userRepository;
    this.passwordEncoder = passwordEncoder;
    this.validator = validator;
    this.email = email == null ? "" : email.trim();
    this.password = password == null ? "" : password;
  }

  @Override
  @Transactional
  public void run(ApplicationArguments args) {
    if (userRepository.existsByRole(User.Role.ADMIN)) {
      return;
    }
    if (email.isEmpty() || password.isEmpty()) {
      log.warn(
          "No administrator exists. Set BOOTSTRAP_ADMIN_EMAIL and BOOTSTRAP_ADMIN_PASSWORD to"
              + " create the first one.");
      return;
    }
    LoginRequest credentials = new LoginRequest();
    credentials.setEmail(email);
    credentials.setPassword(password);
    if (!validator.validate(credentials).isEmpty()) {
      throw new IllegalStateException(
          "BOOTSTRAP_ADMIN_EMAIL must be a valid email address and BOOTSTRAP_ADMIN_PASSWORD must"
              + " not be blank, or the administrator could not log in");
    }
    if (password.length() < MIN_PASSWORD_LENGTH) {
      throw new IllegalStateException(
          "BOOTSTRAP_ADMIN_PASSWORD must be at least " + MIN_PASSWORD_LENGTH + " characters");
    }
    if (userRepository.existsByEmail(email)) {
      log.error(
          "Not creating the first administrator: an account with email={} already exists and will"
              + " not be promoted. Choose a different BOOTSTRAP_ADMIN_EMAIL.",
          email);
      return;
    }

    User admin = new User();
    admin.setEmail(email);
    admin.setPasswordHash(passwordEncoder.encode(password));
    admin.setDisplayName("Administrator");
    admin.setEmailVerified(true);
    admin.setRoles(Set.of(User.Role.ADMIN, User.Role.USER));
    userRepository.save(admin);
    log.info("Created the first administrator: email={}", email);
  }
}
