package com.otterworks.auth.security;

import com.otterworks.auth.config.OidcProperties;
import com.otterworks.auth.entity.User;
import java.time.Instant;
import java.util.List;
import java.util.UUID;
import org.springframework.security.oauth2.jose.jws.MacAlgorithm;
import org.springframework.security.oauth2.jwt.JwsHeader;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.oauth2.jwt.JwtClaimsSet;
import org.springframework.security.oauth2.jwt.JwtDecoder;
import org.springframework.security.oauth2.jwt.JwtEncoder;
import org.springframework.security.oauth2.jwt.JwtEncoderParameters;
import org.springframework.stereotype.Component;

/** Issues and validates OIDC access and refresh tokens through Spring Security's JOSE stack. */
@Component
public class OidcTokenService {

  public static final String TOKEN_TYPE_CLAIM = "type";

  private final JwtEncoder jwtEncoder;
  private final JwtDecoder jwtDecoder;
  private final OidcProperties oidc;

  public OidcTokenService(JwtEncoder jwtEncoder, JwtDecoder jwtDecoder, OidcProperties oidc) {
    this.jwtEncoder = jwtEncoder;
    this.jwtDecoder = jwtDecoder;
    this.oidc = oidc;
  }

  public String generateAccessToken(User user) {
    Instant now = Instant.now();
    JwtClaimsSet claims =
        JwtClaimsSet.builder()
            .issuer(oidc.getIssuer())
            .audience(List.of(oidc.getClientId()))
            .subject(user.getId().toString())
            .claim("email", user.getEmail())
            .claim("name", user.getDisplayName())
            .claim("roles", user.getRoles().stream().map(Enum::name).toList())
            .claim(TOKEN_TYPE_CLAIM, "access")
            .issuedAt(now)
            .expiresAt(now.plusSeconds(oidc.getAccessTokenExpiry()))
            .build();
    return encode(claims).getTokenValue();
  }

  public Jwt generateRefreshToken(User user) {
    Instant now = Instant.now();
    JwtClaimsSet claims =
        JwtClaimsSet.builder()
            .issuer(oidc.getIssuer())
            .audience(List.of(oidc.getClientId()))
            .subject(user.getId().toString())
            .id(UUID.randomUUID().toString())
            .claim(TOKEN_TYPE_CLAIM, "refresh")
            .issuedAt(now)
            .expiresAt(now.plusSeconds(oidc.getRefreshTokenExpiry()))
            .build();
    return encode(claims);
  }

  /** Validates signature, issuer, audience and expiry, and requires a refresh token. */
  public Jwt validateRefreshToken(String token) {
    Jwt jwt = jwtDecoder.decode(token);
    if (!"refresh".equals(jwt.getClaimAsString(TOKEN_TYPE_CLAIM))) {
      throw new IllegalArgumentException("Token is not a refresh token");
    }
    return jwt;
  }

  public long getAccessTokenExpiry() {
    return oidc.getAccessTokenExpiry();
  }

  public long getRefreshTokenExpiry() {
    return oidc.getRefreshTokenExpiry();
  }

  private Jwt encode(JwtClaimsSet claims) {
    JwsHeader header = JwsHeader.with(MacAlgorithm.HS256).build();
    return jwtEncoder.encode(JwtEncoderParameters.from(header, claims));
  }
}
