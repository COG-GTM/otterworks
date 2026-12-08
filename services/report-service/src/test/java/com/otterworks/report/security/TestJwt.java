package com.otterworks.report.security;

import io.jsonwebtoken.Jwts;
import io.jsonwebtoken.security.Keys;

import java.nio.charset.StandardCharsets;
import java.util.Arrays;
import java.util.Date;

/**
 * Mints tokens shaped like auth-service access tokens (sub, roles, type=access), signed
 * with the test profile's {@code otterworks.security.jwt-secret}.
 */
public final class TestJwt {

    public static final String SECRET = "report-service-test-only-hmac-key-0123456789abcdef";

    private TestJwt() {
    }

    public static String bearer(String userId, String... roles) {
        return "Bearer " + token(SECRET, userId, "access", new Date(System.currentTimeMillis() + 600_000L), roles);
    }

    public static String token(String secret, String userId, String type, Date expiresAt, String... roles) {
        return Jwts.builder()
                .setSubject(userId)
                .claim("email", userId + "@example.test")
                .claim("roles", Arrays.asList(roles))
                .claim("type", type)
                .setIssuedAt(new Date())
                .setExpiration(expiresAt)
                .signWith(Keys.hmacShaKeyFor(secret.getBytes(StandardCharsets.UTF_8)))
                .compact();
    }
}
