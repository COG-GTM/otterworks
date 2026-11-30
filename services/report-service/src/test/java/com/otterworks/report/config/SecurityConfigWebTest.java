package com.otterworks.report.config;

import org.junit.jupiter.api.Test;
import org.springdoc.core.service.OpenAPIService;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.client.TestRestTemplate;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.util.ReflectionTestUtils;

import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Runs against a real servlet container so error dispatches to /error go through the
 * security filter chain (MockMvc does not perform them).
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT,
        properties = "spring.datasource.url=jdbc:h2:mem:security-web-test;DB_CLOSE_DELAY=-1")
@ActiveProfiles("test")
public class SecurityConfigWebTest {

    @Autowired
    private TestRestTemplate restTemplate;

    @Autowired
    private OpenAPIService openAPIService;

    @Test
    public void invalidReportRequestReturns400NotForbidden() {
        HttpHeaders headers = new HttpHeaders();
        headers.setContentType(MediaType.APPLICATION_JSON);
        ResponseEntity<String> response = restTemplate.postForEntity("/api/v1/reports",
                new HttpEntity<>("{\"category\":\"USAGE_ANALYTICS\",\"reportType\":\"PDF\"}", headers),
                String.class);
        assertEquals(HttpStatus.BAD_REQUEST, response.getStatusCode());
    }

    @Test
    public void openApiDocsAreServedAsJsonAndYaml() {
        assertEquals(HttpStatus.OK, restTemplate.getForEntity("/v3/api-docs", String.class).getStatusCode());
        assertEquals(HttpStatus.OK, restTemplate.getForEntity("/v3/api-docs.yaml", String.class).getStatusCode());
    }

    @Test
    public void openApiCacheDoesNotGrowWithCallerSuppliedLocales() {
        for (int i = 0; i < 5; i++) {
            HttpHeaders headers = new HttpHeaders();
            headers.set(HttpHeaders.ACCEPT_LANGUAGE, "en-x-" + i);
            ResponseEntity<String> response = restTemplate.exchange("/v3/api-docs",
                    org.springframework.http.HttpMethod.GET, new HttpEntity<>(headers), String.class);
            assertEquals(HttpStatus.OK, response.getStatusCode());
        }
        Map<?, ?> cache = (Map<?, ?>) ReflectionTestUtils.getField(openAPIService, "cachedOpenAPI");
        assertEquals(1, cache.size(), "cached OpenAPI documents: " + cache.keySet());
    }

    @Test
    public void openApiServerUrlIsFixedRatherThanDerivedFromRequestHost() {
        String docs = restTemplate.getForObject("/v3/api-docs", String.class);
        assertTrue(docs.contains("\"servers\":[{\"url\":\"/\""), docs);
    }
}
