package com.otterworks.report.config;

import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.boot.test.web.client.TestRestTemplate;
import org.springframework.http.HttpEntity;
import org.springframework.http.HttpHeaders;
import org.springframework.http.HttpStatus;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.test.context.ActiveProfiles;

import static org.junit.jupiter.api.Assertions.assertEquals;

/**
 * Runs against a real servlet container so error dispatches to /error go through the
 * security filter chain (MockMvc does not perform them).
 */
@SpringBootTest(webEnvironment = SpringBootTest.WebEnvironment.RANDOM_PORT)
@ActiveProfiles("test")
public class SecurityConfigWebTest {

    @Autowired
    private TestRestTemplate restTemplate;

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
}
