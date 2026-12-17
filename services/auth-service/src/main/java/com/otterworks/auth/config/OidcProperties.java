package com.otterworks.auth.config;

import lombok.Getter;
import lombok.Setter;
import org.springframework.boot.context.properties.ConfigurationProperties;
import org.springframework.context.annotation.Configuration;

@Configuration
@ConfigurationProperties(prefix = "oidc")
@Getter
@Setter
public class OidcProperties {
  private String issuer;
  private String clientId;
  private String clientSecret;
  private long accessTokenExpiry = 3600;
  private long refreshTokenExpiry = 2592000;
}
