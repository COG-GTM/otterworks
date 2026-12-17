package com.otterworks.auth.security;

import static org.assertj.core.api.Assertions.*;

import com.otterworks.auth.config.OidcConfig;
import com.otterworks.auth.config.OidcProperties;
import com.otterworks.auth.entity.User;
import java.time.Instant;
import java.util.List;
import java.util.Set;
import java.util.UUID;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.security.oauth2.jose.jws.MacAlgorithm;
import org.springframework.security.oauth2.jwt.JwsHeader;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.oauth2.jwt.JwtClaimsSet;
import org.springframework.security.oauth2.jwt.JwtDecoder;
import org.springframework.security.oauth2.jwt.JwtEncoderParameters;
import org.springframework.security.oauth2.jwt.JwtException;

class OidcTokenServiceTest {

  private static final String ISSUER = "http://auth-service.test";
  private static final String CLIENT_ID = "otterworks-test";

  private OidcTokenService tokenService;
  private JwtDecoder jwtDecoder;
  private User testUser;

  private static OidcProperties properties(String issuer, String clientId, long accessExpiry) {
    OidcProperties props = new OidcProperties();
    props.setIssuer(issuer);
    props.setClientId(clientId);
    props.setClientSecret(UUID.randomUUID() + "-" + UUID.randomUUID());
    props.setAccessTokenExpiry(accessExpiry);
    return props;
  }

  private static OidcTokenService service(OidcProperties props) {
    OidcConfig config = new OidcConfig(props);
    return new OidcTokenService(config.jwtEncoder(), config.jwtDecoder(), props);
  }

  @BeforeEach
  void setUp() {
    OidcProperties props = properties(ISSUER, CLIENT_ID, 3600);
    OidcConfig config = new OidcConfig(props);
    jwtDecoder = config.jwtDecoder();
    tokenService = new OidcTokenService(config.jwtEncoder(), jwtDecoder, props);

    testUser = new User();
    testUser.setId(UUID.randomUUID());
    testUser.setEmail("test@otterworks.dev");
    testUser.setDisplayName("Test User");
    testUser.setRoles(Set.of(User.Role.USER));
  }

  @Test
  void accessToken_carriesValidatedOidcClaims() {
    Jwt jwt = jwtDecoder.decode(tokenService.generateAccessToken(testUser));

    assertThat(jwt.getSubject()).isEqualTo(testUser.getId().toString());
    assertThat(jwt.getClaimAsString("iss")).isEqualTo(ISSUER);
    assertThat(jwt.getAudience()).containsExactly(CLIENT_ID);
    assertThat(jwt.getClaimAsString("email")).isEqualTo("test@otterworks.dev");
    assertThat(jwt.getClaimAsStringList("roles")).containsExactly("USER");
    assertThat(jwt.getClaimAsString("type")).isEqualTo("access");
    assertThat(jwt.getExpiresAt()).isAfter(jwt.getIssuedAt());
  }

  @Test
  void refreshToken_roundTripsWithJti() {
    Jwt issued = tokenService.generateRefreshToken(testUser);

    Jwt validated = tokenService.validateRefreshToken(issued.getTokenValue());

    assertThat(validated.getId()).isEqualTo(issued.getId()).isNotBlank();
    assertThat(validated.getSubject()).isEqualTo(testUser.getId().toString());
  }

  @Test
  void validateRefreshToken_rejectsAccessToken() {
    String accessToken = tokenService.generateAccessToken(testUser);

    assertThatThrownBy(() -> tokenService.validateRefreshToken(accessToken))
        .isInstanceOf(IllegalArgumentException.class)
        .hasMessage("Token is not a refresh token");
  }

  @Test
  void decoder_rejectsTokenFromAnotherAudience() {
    OidcProperties other = properties(ISSUER, "another-client", 3600);
    other.setClientSecret(UUID.randomUUID() + "-" + UUID.randomUUID());
    String foreign = service(other).generateAccessToken(testUser);

    assertThatThrownBy(() -> jwtDecoder.decode(foreign)).isInstanceOf(JwtException.class);
  }

  @Test
  void decoder_rejectsWrongIssuerOrAudienceEvenWithSameSecret() {
    OidcProperties props = properties(ISSUER, CLIENT_ID, 3600);
    OidcProperties wrongIssuer = properties("http://evil.test", CLIENT_ID, 3600);
    wrongIssuer.setClientSecret(props.getClientSecret());
    OidcProperties wrongAudience = properties(ISSUER, "another-client", 3600);
    wrongAudience.setClientSecret(props.getClientSecret());
    JwtDecoder decoder = new OidcConfig(props).jwtDecoder();

    String badIss = service(wrongIssuer).generateAccessToken(testUser);
    String badAud = service(wrongAudience).generateAccessToken(testUser);

    assertThatThrownBy(() -> decoder.decode(badIss)).isInstanceOf(JwtException.class);
    assertThatThrownBy(() -> decoder.decode(badAud)).isInstanceOf(JwtException.class);
  }

  @Test
  void decoder_rejectsExpiredToken() {
    OidcProperties props = properties(ISSUER, CLIENT_ID, 3600);
    OidcConfig config = new OidcConfig(props);
    Instant issued = Instant.now().minusSeconds(600);
    JwtClaimsSet claims =
        JwtClaimsSet.builder()
            .issuer(ISSUER)
            .audience(List.of(CLIENT_ID))
            .subject(testUser.getId().toString())
            .claim("type", "access")
            .issuedAt(issued)
            .expiresAt(issued.plusSeconds(300))
            .build();
    String expired =
        config
            .jwtEncoder()
            .encode(JwtEncoderParameters.from(JwsHeader.with(MacAlgorithm.HS256).build(), claims))
            .getTokenValue();

    assertThatThrownBy(() -> config.jwtDecoder().decode(expired)).isInstanceOf(JwtException.class);
  }

  @Test
  void decoder_rejectsGarbage() {
    assertThatThrownBy(() -> jwtDecoder.decode("not-a-jwt")).isInstanceOf(JwtException.class);
  }
}
