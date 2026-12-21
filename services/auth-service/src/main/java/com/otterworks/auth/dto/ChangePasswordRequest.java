package com.otterworks.auth.dto;

import jakarta.validation.constraints.AssertTrue;
import jakarta.validation.constraints.NotBlank;
import jakarta.validation.constraints.Size;
import java.nio.charset.StandardCharsets;
import lombok.Data;

@Data
public class ChangePasswordRequest {
  @NotBlank private String currentPassword;

  @NotBlank
  @Size(min = 8, max = 128)
  private String newPassword;

  // BCryptPasswordEncoder.encode rejects input over 72 bytes, so enforce it at validation time.
  @AssertTrue(message = "password must be at most 72 bytes")
  boolean isNewPasswordWithinBcryptLimit() {
    return newPassword == null || newPassword.getBytes(StandardCharsets.UTF_8).length <= 72;
  }
}
