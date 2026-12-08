package com.otterworks.report.security;

import io.jsonwebtoken.Claims;
import io.jsonwebtoken.JwtException;
import io.jsonwebtoken.JwtParser;
import io.jsonwebtoken.Jwts;
import io.jsonwebtoken.security.Keys;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpHeaders;
import org.springframework.security.authentication.UsernamePasswordAuthenticationToken;
import org.springframework.security.core.authority.SimpleGrantedAuthority;
import org.springframework.security.core.context.SecurityContextHolder;
import org.springframework.web.filter.OncePerRequestFilter;

import javax.servlet.FilterChain;
import javax.servlet.ServletException;
import javax.servlet.http.HttpServletRequest;
import javax.servlet.http.HttpServletResponse;
import java.io.IOException;
import java.nio.charset.StandardCharsets;
import java.util.Collections;
import java.util.List;
import java.util.stream.Collectors;

/**
 * Authenticates the caller from the auth-service access token the gateway forwards in the
 * Authorization header. The report service verifies the token itself rather than trusting
 * X-User-ID, so it stays closed even when reached without the gateway (e.g. via its own ingress).
 * Without a usable secret no request authenticates.
 */
public class JwtAuthenticationFilter extends OncePerRequestFilter {

    private static final Logger logger = LoggerFactory.getLogger(JwtAuthenticationFilter.class);
    private static final String BEARER_PREFIX = "Bearer ";

    private final JwtParser parser;

    public JwtAuthenticationFilter(String secret) {
        JwtParser configured = null;
        if (secret == null || secret.isEmpty()) {
            logger.error("JWT_SECRET is not set; every /api/v1/reports request will be rejected with 401");
        } else {
            try {
                configured = Jwts.parserBuilder()
                        .setSigningKey(Keys.hmacShaKeyFor(secret.getBytes(StandardCharsets.UTF_8)))
                        .build();
            } catch (JwtException e) {
                logger.error("JWT_SECRET is unusable ({}); every /api/v1/reports request will be rejected with 401",
                        e.getMessage());
            }
        }
        this.parser = configured;
    }

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response, FilterChain chain)
            throws ServletException, IOException {
        String header = request.getHeader(HttpHeaders.AUTHORIZATION);
        if (parser != null && header != null && header.startsWith(BEARER_PREFIX)) {
            try {
                Claims claims = parser.parseClaimsJws(header.substring(BEARER_PREFIX.length()).trim()).getBody();
                String userId = claims.getSubject();
                if (userId != null && !userId.isEmpty() && "access".equals(claims.get("type", String.class))) {
                    List<SimpleGrantedAuthority> authorities = rolesOf(claims).stream()
                            .map(role -> new SimpleGrantedAuthority("ROLE_" + role.toUpperCase()))
                            .collect(Collectors.toList());
                    SecurityContextHolder.getContext().setAuthentication(
                            new UsernamePasswordAuthenticationToken(userId, null, authorities));
                }
            } catch (JwtException | IllegalArgumentException e) {
                logger.debug("Rejected report-service token: {}", e.getMessage());
            }
        }
        chain.doFilter(request, response);
    }

    private static List<String> rolesOf(Claims claims) {
        Object roles = claims.get("roles");
        if (!(roles instanceof List)) {
            return Collections.emptyList();
        }
        return ((List<?>) roles).stream().map(String::valueOf).collect(Collectors.toList());
    }
}
