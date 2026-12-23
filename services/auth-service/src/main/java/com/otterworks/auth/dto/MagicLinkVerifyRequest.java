package com.otterworks.auth.dto;

import jakarta.validation.constraints.NotBlank;
import lombok.Data;
import lombok.ToString;

@Data
public class MagicLinkVerifyRequest {
  @NotBlank @ToString.Exclude private String token;
}
