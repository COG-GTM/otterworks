package com.otterworks.auth.controller;

import static org.assertj.core.api.Assertions.assertThat;
import static org.mockito.ArgumentMatchers.any;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.atLeastOnce;
import static org.mockito.Mockito.doThrow;
import static org.mockito.Mockito.never;
import static org.mockito.Mockito.verify;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.content;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.otterworks.auth.entity.User;
import com.otterworks.auth.repository.RefreshTokenRepository;
import com.otterworks.auth.repository.UserRepository;
import com.otterworks.auth.service.MagicLinkSender;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.Callable;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.mockito.ArgumentCaptor;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.mock.mockito.MockBean;
import org.springframework.boot.testcontainers.service.connection.ServiceConnection;
import org.springframework.data.redis.core.StringRedisTemplate;
import org.springframework.http.MediaType;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.web.servlet.MockMvc;
import org.springframework.test.web.servlet.ResultActions;
import org.testcontainers.containers.GenericContainer;
import org.testcontainers.junit.jupiter.Container;
import org.testcontainers.junit.jupiter.Testcontainers;

@SpringBootTest
@AutoConfigureMockMvc
@ActiveProfiles("test")
@Testcontainers
class MagicLinkIntegrationTest {

  private static final String EMAIL = "magic@otterworks.dev";
  private static final String TOKEN_KEYS = "auth:magic-link:token:*";
  private static final String RATE_KEY = "auth:magic-link:rate:" + EMAIL;

  @Container
  @ServiceConnection(name = "redis")
  static final GenericContainer<?> REDIS =
      new GenericContainer<>("redis:7-alpine").withExposedPorts(6379);

  @Autowired private MockMvc mockMvc;
  @Autowired private ObjectMapper objectMapper;
  @Autowired private UserRepository userRepository;
  @Autowired private RefreshTokenRepository refreshTokenRepository;
  @Autowired private StringRedisTemplate redisTemplate;
  @MockBean private MagicLinkSender magicLinkSender;

  @BeforeEach
  void setUp() {
    refreshTokenRepository.deleteAll();
    userRepository.deleteAll();
    redisTemplate.delete(redisTemplate.keys("auth:magic-link:*"));

    User user = new User();
    user.setEmail(EMAIL);
    user.setPasswordHash("unused");
    user.setDisplayName("Magic User");
    user.setRoles(Set.of(User.Role.USER));
    userRepository.save(user);
  }

  @Test
  void validToken_shouldReturnWorkingTokenPair() throws Exception {
    String body =
        verifyToken(requestToken())
            .andExpect(status().isOk())
            .andExpect(jsonPath("$.tokenType").value("Bearer"))
            .andExpect(jsonPath("$.user.email").value(EMAIL))
            .andReturn()
            .getResponse()
            .getContentAsString();
    JsonNode json = objectMapper.readTree(body);

    mockMvc
        .perform(
            get("/api/v1/auth/profile")
                .header("Authorization", "Bearer " + json.get("accessToken").asText()))
        .andExpect(status().isOk())
        .andExpect(jsonPath("$.email").value(EMAIL));
    mockMvc
        .perform(
            post("/api/v1/auth/refresh")
                .header("Authorization", "Bearer " + json.get("refreshToken").asText()))
        .andExpect(status().isOk());
    assertThat(userRepository.findByEmail(EMAIL).orElseThrow().getLastLoginAt()).isNotNull();
  }

  @Test
  void issuedToken_shouldBeStoredHashedWithFifteenMinuteTtl() throws Exception {
    String token = requestToken();

    Set<String> keys = redisTemplate.keys(TOKEN_KEYS);
    assertThat(keys).hasSize(1);
    String key = keys.iterator().next();
    assertThat(key).doesNotContain(token);
    assertThat(redisTemplate.getExpire(key))
        .isBetween(Duration.ofMinutes(14).toSeconds(), Duration.ofMinutes(15).toSeconds());
  }

  @Test
  void expiredToken_shouldBeRejected() throws Exception {
    String token = requestToken();
    redisTemplate.expireAt(
        redisTemplate.keys(TOKEN_KEYS).iterator().next(), Instant.now().minusSeconds(1));

    verifyToken(token)
        .andExpect(status().isBadRequest())
        .andExpect(jsonPath("$.message").value("Invalid or expired magic link"));
  }

  @Test
  void replayedToken_shouldBeRejected() throws Exception {
    String token = requestToken();

    verifyToken(token).andExpect(status().isOk());
    verifyToken(token).andExpect(status().isBadRequest());
  }

  @Test
  void concurrentVerification_shouldSucceedOnlyOnce() throws Exception {
    String token = requestToken();
    ExecutorService executor = Executors.newFixedThreadPool(8);
    try {
      Callable<Integer> attempt = () -> verifyToken(token).andReturn().getResponse().getStatus();
      List<Integer> statuses = new ArrayList<>();
      for (Future<Integer> future : executor.invokeAll(Collections.nCopies(8, attempt))) {
        statuses.add(future.get());
      }

      assertThat(statuses).containsOnlyOnce(200).containsOnly(200, 400);
    } finally {
      executor.shutdownNow();
    }
  }

  @Test
  void unknownToken_shouldBeRejected() throws Exception {
    verifyToken("not-a-real-token").andExpect(status().isBadRequest());
    verifyToken("").andExpect(status().isBadRequest());
  }

  @Test
  void tokenForDeletedUser_shouldBeRejected() throws Exception {
    String token = requestToken();
    userRepository.deleteAll();

    verifyToken(token)
        .andExpect(status().isBadRequest())
        .andExpect(jsonPath("$.message").value("Invalid or expired magic link"));
  }

  @Test
  void sixthRequestWithinAnHour_shouldBeRateLimited() throws Exception {
    for (int i = 0; i < 5; i++) {
      requestLink(EMAIL).andExpect(status().isAccepted());
    }

    requestLink(EMAIL).andExpect(status().isTooManyRequests());
    requestLink("Magic@OtterWorks.dev").andExpect(status().isTooManyRequests());
    requestLink("other@otterworks.dev").andExpect(status().isAccepted());
    assertThat(redisTemplate.getExpire(RATE_KEY))
        .isBetween(Duration.ofMinutes(59).toSeconds(), Duration.ofHours(1).toSeconds());
  }

  @Test
  void rateLimit_shouldFreeSlotsAsRequestsAgeOut() throws Exception {
    long now = Instant.now().toEpochMilli();
    redisTemplate.opsForZSet().add(RATE_KEY, "aged-out", now - Duration.ofMinutes(61).toMillis());
    long recent = now - Duration.ofMinutes(59).toMillis();
    for (int i = 0; i < 4; i++) {
      redisTemplate.opsForZSet().add(RATE_KEY, "recent-" + i, recent);
    }

    requestLink(EMAIL).andExpect(status().isAccepted());
    requestLink(EMAIL).andExpect(status().isTooManyRequests());
  }

  @Test
  void unknownEmail_shouldBeIndistinguishableFromKnownEmail() throws Exception {
    String unknown = "nobody@otterworks.dev";
    for (int i = 0; i < 5; i++) {
      requestLink(unknown).andExpect(status().isAccepted()).andExpect(content().string(""));
    }
    requestLink(unknown).andExpect(status().isTooManyRequests());

    verify(magicLinkSender, never()).send(any(), anyString());
    assertThat(redisTemplate.keys(TOKEN_KEYS)).isEmpty();
    assertThat(redisTemplate.hasKey("auth:magic-link:decoy")).isTrue();
    requestLink(EMAIL).andExpect(status().isAccepted()).andExpect(content().string(""));
  }

  @Test
  void deliveryFailure_shouldStillReturnAccepted() throws Exception {
    doThrow(new IllegalStateException("smtp down")).when(magicLinkSender).send(any(), anyString());

    requestLink(EMAIL).andExpect(status().isAccepted());
  }

  @Test
  void invalidEmail_shouldBeRejected() throws Exception {
    requestLink("not-an-email").andExpect(status().isBadRequest());
  }

  private String requestToken() throws Exception {
    requestLink(EMAIL).andExpect(status().isAccepted());
    ArgumentCaptor<String> token = ArgumentCaptor.forClass(String.class);
    verify(magicLinkSender, atLeastOnce()).send(any(User.class), token.capture());
    return token.getValue();
  }

  private ResultActions requestLink(String email) throws Exception {
    return postJson("/api/v1/auth/magic-link", Map.of("email", email));
  }

  private ResultActions verifyToken(String token) throws Exception {
    return postJson("/api/v1/auth/magic-link/verify", Map.of("token", token));
  }

  private ResultActions postJson(String path, Map<String, String> body) throws Exception {
    return mockMvc.perform(
        post(path)
            .contentType(MediaType.APPLICATION_JSON)
            .content(objectMapper.writeValueAsString(body)));
  }
}
