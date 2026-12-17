package com.otterworks.auth.config;

import com.otterworks.auth.security.OidcTokenService;
import java.util.Set;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.security.config.annotation.method.configuration.EnableMethodSecurity;
import org.springframework.security.config.annotation.web.builders.HttpSecurity;
import org.springframework.security.config.annotation.web.configuration.EnableWebSecurity;
import org.springframework.security.config.http.SessionCreationPolicy;
import org.springframework.security.crypto.bcrypt.BCryptPasswordEncoder;
import org.springframework.security.crypto.password.PasswordEncoder;
import org.springframework.security.oauth2.jwt.BadJwtException;
import org.springframework.security.oauth2.jwt.Jwt;
import org.springframework.security.oauth2.jwt.JwtDecoder;
import org.springframework.security.oauth2.server.resource.authentication.JwtAuthenticationConverter;
import org.springframework.security.oauth2.server.resource.authentication.JwtGrantedAuthoritiesConverter;
import org.springframework.security.oauth2.server.resource.web.BearerTokenResolver;
import org.springframework.security.oauth2.server.resource.web.DefaultBearerTokenResolver;
import org.springframework.security.web.SecurityFilterChain;

@Configuration
@EnableWebSecurity
@EnableMethodSecurity
public class SecurityConfig {

  // Credential endpoints: /refresh carries a refresh token as its bearer, which must not be
  // treated as an access token by the resource server.
  private static final Set<String> TOKEN_ENDPOINTS =
      Set.of("/api/v1/auth/register", "/api/v1/auth/login", "/api/v1/auth/refresh");

  @Bean
  public SecurityFilterChain filterChain(HttpSecurity http, JwtDecoder jwtDecoder)
      throws Exception {
    JwtGrantedAuthoritiesConverter authorities = new JwtGrantedAuthoritiesConverter();
    authorities.setAuthoritiesClaimName("roles");
    authorities.setAuthorityPrefix("ROLE_");
    JwtAuthenticationConverter authenticationConverter = new JwtAuthenticationConverter();
    authenticationConverter.setJwtGrantedAuthoritiesConverter(authorities);

    JwtDecoder accessTokenDecoder =
        token -> {
          Jwt jwt = jwtDecoder.decode(token);
          if (!"access".equals(jwt.getClaimAsString(OidcTokenService.TOKEN_TYPE_CLAIM))) {
            throw new BadJwtException("Not an access token");
          }
          return jwt;
        };

    DefaultBearerTokenResolver defaultResolver = new DefaultBearerTokenResolver();
    BearerTokenResolver bearerTokenResolver =
        request ->
            TOKEN_ENDPOINTS.contains(request.getRequestURI())
                ? null
                : defaultResolver.resolve(request);

    http.csrf(csrf -> csrf.disable()) // nosemgrep: java.spring.security.audit.spring-csrf-disabled
        .sessionManagement(
            session -> session.sessionCreationPolicy(SessionCreationPolicy.STATELESS))
        .authorizeHttpRequests(
            auth ->
                auth.requestMatchers(
                        "/health",
                        "/metrics",
                        "/actuator/health",
                        "/actuator/info",
                        "/actuator/prometheus")
                    .permitAll()
                    .requestMatchers(TOKEN_ENDPOINTS.toArray(String[]::new))
                    .permitAll()
                    .requestMatchers("/api/v1/auth/users/lookup", "/api/v1/auth/users/by-id/**")
                    .authenticated()
                    .requestMatchers("/api/v1/auth/users/**")
                    .hasRole("ADMIN")
                    .anyRequest()
                    .authenticated())
        .oauth2ResourceServer(
            oauth2 ->
                oauth2
                    .bearerTokenResolver(bearerTokenResolver)
                    .jwt(
                        jwt ->
                            jwt.decoder(accessTokenDecoder)
                                .jwtAuthenticationConverter(authenticationConverter)));
    return http.build();
  }

  @Bean
  public PasswordEncoder passwordEncoder() {
    return new BCryptPasswordEncoder(12);
  }
}
