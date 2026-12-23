package com.otterworks.auth.service;

import com.otterworks.auth.dto.AuthResponse;
import com.otterworks.auth.entity.User;
import com.otterworks.auth.exception.RateLimitExceededException;
import com.otterworks.auth.repository.UserRepository;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.security.SecureRandom;
import java.time.Duration;
import java.util.Base64;
import java.util.HexFormat;
import java.util.List;
import java.util.Locale;
import java.util.Optional;
import java.util.UUID;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.data.redis.core.script.RedisScript;
import org.springframework.stereotype.Service;

@Service
public class MagicLinkService {

  static final String TOKEN_KEY_PREFIX = "auth:magic-link:token:";
  static final String RATE_KEY_PREFIX = "auth:magic-link:rate:";
  static final String DECOY_KEY = "auth:magic-link:decoy";
  static final Duration TOKEN_TTL = Duration.ofMinutes(15);
  static final int MAX_REQUESTS_PER_WINDOW = 5;
  static final Duration RATE_WINDOW = Duration.ofHours(1);

  private static final Logger log = LoggerFactory.getLogger(MagicLinkService.class);
  private static final int TOKEN_BYTES = 32;

  // Sliding window: a fixed window would allow twice the limit across a window boundary.
  private static final RedisScript<Long> ACQUIRE_SCRIPT =
      RedisScript.of(
          """
          local time = redis.call('TIME')
          local now = time[1] * 1000 + math.floor(time[2] / 1000)
          local window = tonumber(ARGV[1])
          redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - window)
          if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[2]) then
            return 0
          end
          redis.call('ZADD', KEYS[1], now, ARGV[3])
          redis.call('PEXPIRE', KEYS[1], window)
          return 1
          """,
          Long.class);

  private final StringRedisTemplate redisTemplate;
  private final UserRepository userRepository;
  private final AuthService authService;
  private final MagicLinkSender magicLinkSender;
  private final SecureRandom secureRandom = new SecureRandom();

  public MagicLinkService(
      StringRedisTemplate redisTemplate,
      UserRepository userRepository,
      AuthService authService,
      MagicLinkSender magicLinkSender) {
    this.redisTemplate = redisTemplate;
    this.userRepository = userRepository;
    this.authService = authService;
    this.magicLinkSender = magicLinkSender;
  }

  public void requestMagicLink(String email) {
    // Checked before the user lookup so a 429 does not reveal whether the account exists.
    enforceRateLimit(email);
    Optional<User> user = userRepository.findByEmail(email);

    // Unknown emails do the same token and Redis work, so timing does not reveal accounts either.
    String token = newToken();
    String key = tokenKey(token);
    redisTemplate
        .opsForValue()
        .set(
            user.isPresent() ? key : DECOY_KEY,
            user.map(User::getId).orElseGet(UUID::randomUUID).toString(),
            TOKEN_TTL);
    user.ifPresent(recipient -> deliver(recipient, token));
  }

  public AuthResponse verify(String token) {
    String userId = redisTemplate.opsForValue().getAndDelete(tokenKey(token));
    if (userId == null) {
      throw new IllegalArgumentException("Invalid or expired magic link");
    }
    return authService.loginWithMagicLink(UUID.fromString(userId));
  }

  private void enforceRateLimit(String email) {
    Long acquired =
        redisTemplate.execute(
            ACQUIRE_SCRIPT,
            List.of(RATE_KEY_PREFIX + email.toLowerCase(Locale.ROOT)),
            String.valueOf(RATE_WINDOW.toMillis()),
            String.valueOf(MAX_REQUESTS_PER_WINDOW),
            UUID.randomUUID().toString());
    if (!Long.valueOf(1).equals(acquired)) {
      throw new RateLimitExceededException("Too many magic link requests, try again later");
    }
  }

  private String newToken() {
    byte[] bytes = new byte[TOKEN_BYTES];
    secureRandom.nextBytes(bytes);
    return Base64.getUrlEncoder().withoutPadding().encodeToString(bytes);
  }

  private void deliver(User user, String token) {
    try {
      magicLinkSender.send(user, token);
    } catch (RuntimeException e) {
      // Surfacing this would distinguish known emails from unknown ones.
      log.error("Magic link delivery failed for user: {}", user.getId(), e);
    }
  }

  /** Only the token's hash is stored, so read access to Redis does not grant sign-in. */
  static String tokenKey(String token) {
    try {
      byte[] digest =
          MessageDigest.getInstance("SHA-256").digest(token.getBytes(StandardCharsets.UTF_8));
      return TOKEN_KEY_PREFIX + HexFormat.of().formatHex(digest);
    } catch (NoSuchAlgorithmException e) {
      throw new IllegalStateException("SHA-256 unavailable", e);
    }
  }
}
