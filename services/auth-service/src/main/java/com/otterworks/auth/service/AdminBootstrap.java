package com.otterworks.auth.service;

import com.otterworks.auth.dto.LoginRequest;
import com.otterworks.auth.entity.User;
import com.otterworks.auth.repository.UserRepository;
import jakarta.validation.Validator;
import java.util.Set;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.ApplicationArguments;
import org.springframework.boot.ApplicationRunner;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.stereotype.Component;

/**
 * Creates the first administrator from operator-provided credentials (BOOTSTRAP_ADMIN_EMAIL /
 * BOOTSTRAP_ADMIN_PASSWORD) while no ADMIN exists. There is no default credential.
 */
@Component
public class AdminBootstrap implements ApplicationRunner {

  static final int MIN_PASSWORD_LENGTH = 12;

  private static final Logger log = LoggerFactory.getLogger(AdminBootstrap.class);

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
  public void run(ApplicationArguments args) {
    if (userRepository.existsByRolesContaining(User.Role.ADMIN)) {
      return;
    }
    if (email.isEmpty() || password.isBlank()) {
      log.warn(
          "No administrator exists; set BOOTSTRAP_ADMIN_EMAIL and BOOTSTRAP_ADMIN_PASSWORD to"
              + " create one");
      return;
    }
    if (!validator.validateValue(LoginRequest.class, "email", email).isEmpty()) {
      throw new IllegalStateException("BOOTSTRAP_ADMIN_EMAIL is not a valid email address");
    }
    if (password.length() < MIN_PASSWORD_LENGTH) {
      throw new IllegalStateException(
          "BOOTSTRAP_ADMIN_PASSWORD must be at least " + MIN_PASSWORD_LENGTH + " characters");
    }
    if (userRepository.existsByEmail(email)) {
      log.error(
          "Not bootstrapping administrator: {} is already registered and will not be promoted",
          email);
      return;
    }

    User admin = new User();
    admin.setEmail(email);
    admin.setPasswordHash(passwordEncoder.encode(password));
    admin.setDisplayName("Administrator");
    admin.setEmailVerified(true);
    admin.setRoles(Set.of(User.Role.ADMIN, User.Role.USER));
    try {
      userRepository.save(admin);
    } catch (DataIntegrityViolationException e) {
      if (!userRepository.existsByRolesContaining(User.Role.ADMIN)) {
        throw e;
      }
      log.info("Administrator {} was bootstrapped concurrently by another instance", email);
      return;
    }
    log.info("Bootstrapped first administrator: email={}", email);
  }
}
