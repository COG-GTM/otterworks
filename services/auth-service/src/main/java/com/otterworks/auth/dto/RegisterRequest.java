package com.otterworks.auth.dto;

import jakarta.validation.constraints.AssertTrue;
import jakarta.validation.constraints.Email;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import java.nio.charset.StandardCharsets;
import lombok.Data;

@Data
public class RegisterRequest {
  @NotBlank @Email private String email;

  @NotBlank
  @Size(min = 8, max = 128)
  private String password;

  @NotBlank
  @Size(min = 1, max = 100)
  private String displayName;

  // BCryptPasswordEncoder.encode rejects input over 72 bytes, so enforce it at validation time.
  @AssertTrue(message = "password must be at most 72 bytes")
  boolean isPasswordWithinBcryptLimit() {
    return password == null || password.getBytes(StandardCharsets.UTF_8).length <= 72;
  }
}
