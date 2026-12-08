package com.otterworks.auth.bootstrap;

import static org.assertj.core.api.Assertions.assertThat;
import static org.assertj.core.api.Assertions.assertThatThrownBy;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.mockito.Mockito.when;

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
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.security.crypto.password.PasswordEncoder;

@ExtendWith(MockitoExtension.class)
class AdminBootstrapTest {

  private static final String EMAIL = "ops@example.com";
  private static final String PASSWORD = "operator-chosen-passphrase";

  @Mock private UserRepository userRepository;

  private final PasswordEncoder passwordEncoder = new BCryptPasswordEncoder(4);
  private final Validator validator = Validation.buildDefaultValidatorFactory().getValidator();

  @Test
  void createsFirstAdministratorFromOperatorCredentials() {
    when(userRepository.existsByRole(User.Role.ADMIN)).thenReturn(false);
    when(userRepository.existsByEmail(EMAIL)).thenReturn(false);

    new AdminBootstrap(userRepository, passwordEncoder, validator, EMAIL, PASSWORD).run(null);

    ArgumentCaptor<User> saved = ArgumentCaptor.forClass(User.class);
    verify(userRepository).save(saved.capture());
    assertThat(saved.getValue().getEmail()).isEqualTo(EMAIL);
    assertThat(saved.getValue().getRoles()).isEqualTo(Set.of(User.Role.ADMIN, User.Role.USER));
    assertThat(saved.getValue().getPasswordHash()).isNotEqualTo(PASSWORD);
    assertThat(passwordEncoder.matches(PASSWORD, saved.getValue().getPasswordHash())).isTrue();
  }

  @Test
  void doesNothingWhenAnAdministratorExists() {
    when(userRepository.existsByRole(User.Role.ADMIN)).thenReturn(true);

    new AdminBootstrap(userRepository, passwordEncoder, validator, EMAIL, PASSWORD).run(null);

    verify(userRepository, never()).save(any());
  }

  @Test
  void createsNoAdministratorWithoutOperatorCredentials() {
    when(userRepository.existsByRole(User.Role.ADMIN)).thenReturn(false);

    new AdminBootstrap(userRepository, passwordEncoder, validator, "", "").run(null);

    verify(userRepository, never()).save(any());
  }

  @Test
  void neverPromotesAnExistingAccount() {
    when(userRepository.existsByRole(User.Role.ADMIN)).thenReturn(false);
    when(userRepository.existsByEmail(EMAIL)).thenReturn(true);

    new AdminBootstrap(userRepository, passwordEncoder, validator, EMAIL, PASSWORD).run(null);

    verify(userRepository, never()).save(any());
  }

  @Test
  void rejectsShortPassword() {
    when(userRepository.existsByRole(User.Role.ADMIN)).thenReturn(false);

    assertThatThrownBy(
            () ->
                new AdminBootstrap(userRepository, passwordEncoder, validator, EMAIL, "short")
                    .run(null))
        .isInstanceOf(IllegalStateException.class);
    verify(userRepository, never()).save(any());
  }

  @Test
  void rejectsCredentialsThatCouldNotLogIn() {
    when(userRepository.existsByRole(User.Role.ADMIN)).thenReturn(false);

    assertThatThrownBy(
            () ->
                new AdminBootstrap(
                        userRepository, passwordEncoder, validator, "not-an-email", PASSWORD)
                    .run(null))
        .isInstanceOf(IllegalStateException.class);
    assertThatThrownBy(
            () ->
                new AdminBootstrap(
                        userRepository, passwordEncoder, validator, EMAIL, " ".repeat(16))
                    .run(null))
        .isInstanceOf(IllegalStateException.class);
    verify(userRepository, never()).save(any());
  }
}
