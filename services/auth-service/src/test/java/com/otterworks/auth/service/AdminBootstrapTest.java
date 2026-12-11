package com.otterworks.auth.service;

import static org.assertj.core.api.Assertions.*;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.*;

import com.otterworks.auth.entity.User;
import com.otterworks.auth.repository.UserRepository;
import jakarta.validation.Validation;
import jakarta.validation.Validator;
import java.util.Set;
import org.junit.jupiter.api.Test;
import org.junit.jupiter.api.extension.ExtendWith;
import org.mockito.ArgumentCaptor;
import org.mockito.Mock;
import org.mockito.junit.jupiter.MockitoExtension;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.security.crypto.password.PasswordEncoder;

@ExtendWith(MockitoExtension.class)
class AdminBootstrapTest {

  private static final String EMAIL = "ops@example.com";
  private static final String PASSWORD = "a-long-operator-secret";
  private static final Validator VALIDATOR =
      Validation.buildDefaultValidatorFactory().getValidator();

  @Mock private UserRepository userRepository;
  @Mock private PasswordEncoder passwordEncoder;

  @Test
  void createsAdminFromProvidedCredentialsWhenNoneExists() {
    when(userRepository.existsByRolesContaining(User.Role.ADMIN)).thenReturn(false);
    when(userRepository.existsByEmail(EMAIL)).thenReturn(false);
    when(passwordEncoder.encode(PASSWORD)).thenReturn("encoded");

    new AdminBootstrap(userRepository, passwordEncoder, VALIDATOR, EMAIL, PASSWORD).run(null);

    ArgumentCaptor<User> saved = ArgumentCaptor.forClass(User.class);
    verify(userRepository).save(saved.capture());
    assertThat(saved.getValue().getEmail()).isEqualTo(EMAIL);
    assertThat(saved.getValue().getPasswordHash()).isEqualTo("encoded");
    assertThat(saved.getValue().getRoles()).isEqualTo(Set.of(User.Role.ADMIN, User.Role.USER));
  }

  @Test
  void toleratesConcurrentBootstrapByAnotherInstance() {
    when(userRepository.existsByRolesContaining(User.Role.ADMIN)).thenReturn(false, true);
    when(userRepository.existsByEmail(EMAIL)).thenReturn(false);
    when(userRepository.save(any()))
        .thenThrow(new DataIntegrityViolationException("users_email_key"));

    assertThatCode(
            () ->
                new AdminBootstrap(userRepository, passwordEncoder, VALIDATOR, EMAIL, PASSWORD)
                    .run(null))
        .doesNotThrowAnyException();
  }

  @Test
  void failsWhenTheInsertIsRejectedAndNoAdminExists() {
    when(userRepository.existsByRolesContaining(User.Role.ADMIN)).thenReturn(false);
    when(userRepository.existsByEmail(EMAIL)).thenReturn(false);
    when(userRepository.save(any()))
        .thenThrow(
            new DataIntegrityViolationException("value too long for type character varying(255)"));

    assertThatThrownBy(
            () ->
                new AdminBootstrap(userRepository, passwordEncoder, VALIDATOR, EMAIL, PASSWORD)
                    .run(null))
        .isInstanceOf(DataIntegrityViolationException.class);
  }

  @Test
  void doesNothingWhenAnAdminAlreadyExists() {
    when(userRepository.existsByRolesContaining(User.Role.ADMIN)).thenReturn(true);

    new AdminBootstrap(userRepository, passwordEncoder, VALIDATOR, EMAIL, PASSWORD).run(null);

    verify(userRepository, never()).save(any());
  }

  @Test
  void createsNoAdminWithoutCredentials() {
    when(userRepository.existsByRolesContaining(User.Role.ADMIN)).thenReturn(false);

    new AdminBootstrap(userRepository, passwordEncoder, VALIDATOR, "", "").run(null);
    new AdminBootstrap(userRepository, passwordEncoder, VALIDATOR, null, null).run(null);

    verify(userRepository, never()).save(any());
  }

  @Test
  void rejectsShortPassword() {
    when(userRepository.existsByRolesContaining(User.Role.ADMIN)).thenReturn(false);
    AdminBootstrap bootstrap =
        new AdminBootstrap(userRepository, passwordEncoder, VALIDATOR, EMAIL, "short");

    assertThatThrownBy(() -> bootstrap.run(null)).isInstanceOf(IllegalStateException.class);
    verify(userRepository, never()).save(any());
  }

  @Test
  void rejectsInvalidEmail() {
    when(userRepository.existsByRolesContaining(User.Role.ADMIN)).thenReturn(false);
    AdminBootstrap bootstrap =
        new AdminBootstrap(userRepository, passwordEncoder, VALIDATOR, "not-an-email", PASSWORD);

    assertThatThrownBy(() -> bootstrap.run(null)).isInstanceOf(IllegalStateException.class);
    verify(userRepository, never()).save(any());
  }

  @Test
  void neverPromotesAnExistingAccount() {
    when(userRepository.existsByRolesContaining(User.Role.ADMIN)).thenReturn(false);
    when(userRepository.existsByEmail(EMAIL)).thenReturn(true);

    new AdminBootstrap(userRepository, passwordEncoder, VALIDATOR, EMAIL, PASSWORD).run(null);

    verify(userRepository, never()).save(any());
  }
}
