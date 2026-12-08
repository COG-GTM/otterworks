package com.otterworks.report.controller;

import com.fasterxml.jackson.databind.ObjectMapper;
import com.otterworks.report.model.Report;
import com.otterworks.report.model.ReportCategory;
import com.otterworks.report.model.ReportRequest;
import com.otterworks.report.model.ReportStatus;
import com.otterworks.report.model.ReportType;
import com.otterworks.report.repository.ReportRepository;
import com.otterworks.report.security.TestJwt;
import org.junit.Rule;
import org.junit.Test;
import org.junit.rules.TemporaryFolder;
import org.junit.runner.RunWith;
import io.jsonwebtoken.CompressionCodecs;
import io.jsonwebtoken.Jwts;
import io.jsonwebtoken.security.Keys;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.boot.test.autoconfigure.web.servlet.AutoConfigureMockMvc;
import org.springframework.boot.test.context.SpringBootTest;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.test.context.ActiveProfiles;
import org.springframework.test.context.junit4.SpringRunner;
import org.springframework.test.web.servlet.MockMvc;

import javax.crypto.Mac;
import javax.crypto.spec.SecretKeySpec;
import java.io.File;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.Base64;
import java.util.Date;
import java.util.UUID;

import static org.hamcrest.Matchers.everyItem;
import static org.hamcrest.Matchers.hasSize;
import static org.hamcrest.Matchers.is;
import static org.junit.Assert.assertTrue;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.delete;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;
import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.post;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.jsonPath;
import static org.springframework.test.web.servlet.result.MockMvcResultMatchers.status;

/**
 * Regression tests for sfind-9f8b1a6e: callers must be authenticated, may only reach their own
 * reports, and only admins may generate audit, compliance and user-activity reports.
 */
@RunWith(SpringRunner.class)
@SpringBootTest
@AutoConfigureMockMvc
@ActiveProfiles("test")
public class ReportAuthorizationIntegrationTest {

    @Rule
    public TemporaryFolder tmp = new TemporaryFolder();

    @Autowired
    private MockMvc mockMvc;

    @Autowired
    private ObjectMapper objectMapper;

    @Autowired
    private ReportRepository reportRepository;

    private final String alice = "alice-" + UUID.randomUUID();
    private final String mallory = "mallory-" + UUID.randomUUID();

    @Test
    public void unauthenticatedRequestsAreRejected() throws Exception {
        Report report = completedReportOwnedBy(alice, ReportCategory.USAGE_ANALYTICS);

        mockMvc.perform(get("/api/v1/reports/" + report.getId())).andExpect(status().isUnauthorized());
        mockMvc.perform(get("/api/v1/reports/" + report.getId() + "/download")).andExpect(status().isUnauthorized());
        mockMvc.perform(delete("/api/v1/reports/" + report.getId())).andExpect(status().isUnauthorized());
        mockMvc.perform(get("/api/v1/reports").param("userId", alice)).andExpect(status().isUnauthorized());
        mockMvc.perform(post("/api/v1/reports")
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(json(request(ReportCategory.USAGE_ANALYTICS, alice))))
                .andExpect(status().isUnauthorized());
    }

    @Test
    public void tokenSignedWithAnotherSecretIsRejected() throws Exception {
        String forged = TestJwt.token("attacker-chosen-secret-that-is-long-enough-0123456789", alice,
                "access", new Date(System.currentTimeMillis() + 600_000L), "ADMIN");

        mockMvc.perform(get("/api/v1/reports").header(HttpHeaders.AUTHORIZATION, "Bearer " + forged))
                .andExpect(status().isUnauthorized());
    }

    @Test
    public void expiredAndRefreshTokensAreRejected() throws Exception {
        String expired = TestJwt.token(TestJwt.SECRET, alice, "access", new Date(System.currentTimeMillis() - 60_000L));
        String refresh = TestJwt.token(TestJwt.SECRET, alice, "refresh", new Date(System.currentTimeMillis() + 600_000L));

        mockMvc.perform(get("/api/v1/reports").header(HttpHeaders.AUTHORIZATION, "Bearer " + expired))
                .andExpect(status().isUnauthorized());
        mockMvc.perform(get("/api/v1/reports").header(HttpHeaders.AUTHORIZATION, "Bearer " + refresh))
                .andExpect(status().isUnauthorized());
    }

    @Test
    public void bearerSchemeIsCaseInsensitive() throws Exception {
        String token = TestJwt.bearer(alice, "USER").substring("Bearer ".length());

        mockMvc.perform(get("/api/v1/reports").header(HttpHeaders.AUTHORIZATION, "bearer " + token))
                .andExpect(status().isOk());
    }

    @Test
    public void compressedTokensAreRejectedBeforeInflation() throws Exception {
        String compressed = Jwts.builder()
                .setSubject(alice)
                .claim("type", "access")
                .setExpiration(new Date(System.currentTimeMillis() + 600_000L))
                .compressWith(CompressionCodecs.DEFLATE)
                .signWith(Keys.hmacShaKeyFor(TestJwt.SECRET.getBytes(StandardCharsets.UTF_8)))
                .compact();

        mockMvc.perform(get("/api/v1/reports").header(HttpHeaders.AUTHORIZATION, "Bearer " + compressed))
                .andExpect(status().isUnauthorized());
    }

    @Test
    public void legacyCompressionHeaderIsRejectedBeforeInflation() throws Exception {
        String zipped = Jwts.builder()
                .setSubject(alice)
                .claim("type", "access")
                .setExpiration(new Date(System.currentTimeMillis() + 600_000L))
                .compressWith(CompressionCodecs.DEFLATE)
                .signWith(Keys.hmacShaKeyFor(TestJwt.SECRET.getBytes(StandardCharsets.UTF_8)))
                .compact();
        String header = Base64.getUrlEncoder().withoutPadding()
                .encodeToString("{\"alg\":\"HS256\",\"calg\":\"DEF\"}".getBytes(StandardCharsets.UTF_8));
        String signingInput = header + "." + zipped.split("\\.")[1];
        Mac mac = Mac.getInstance("HmacSHA256");
        mac.init(new SecretKeySpec(TestJwt.SECRET.getBytes(StandardCharsets.UTF_8), "HmacSHA256"));
        String signature = Base64.getUrlEncoder().withoutPadding()
                .encodeToString(mac.doFinal(signingInput.getBytes(StandardCharsets.UTF_8)));

        mockMvc.perform(get("/api/v1/reports").header(HttpHeaders.AUTHORIZATION, "Bearer " + signingInput + "." + signature))
                .andExpect(status().isUnauthorized());
    }

    @Test
    public void otherUserCannotReadDownloadOrDeleteReport() throws Exception {
        Report report = completedReportOwnedBy(alice, ReportCategory.USAGE_ANALYTICS);
        String asMallory = TestJwt.bearer(mallory, "USER");

        mockMvc.perform(get("/api/v1/reports/" + report.getId()).header(HttpHeaders.AUTHORIZATION, asMallory))
                .andExpect(status().isNotFound());
        mockMvc.perform(get("/api/v1/reports/" + report.getId() + "/download").header(HttpHeaders.AUTHORIZATION, asMallory))
                .andExpect(status().isNotFound());
        mockMvc.perform(delete("/api/v1/reports/" + report.getId()).header(HttpHeaders.AUTHORIZATION, asMallory))
                .andExpect(status().isNotFound());

        assertTrue("report must survive another user's delete", reportRepository.existsById(report.getId()));
        assertTrue("report file must survive another user's delete", new File(report.getFilePath()).exists());
    }

    @Test
    public void ownerCanReadDownloadAndDeleteReport() throws Exception {
        Report report = completedReportOwnedBy(alice, ReportCategory.USAGE_ANALYTICS);
        String asAlice = TestJwt.bearer(alice, "USER");

        mockMvc.perform(get("/api/v1/reports/" + report.getId()).header(HttpHeaders.AUTHORIZATION, asAlice))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.requestedBy", is(alice)));
        mockMvc.perform(get("/api/v1/reports/" + report.getId() + "/download").header(HttpHeaders.AUTHORIZATION, asAlice))
                .andExpect(status().isOk());
        mockMvc.perform(delete("/api/v1/reports/" + report.getId()).header(HttpHeaders.AUTHORIZATION, asAlice))
                .andExpect(status().isNoContent());
    }

    @Test
    public void requestedByInBodyIsIgnoredInFavourOfTokenSubject() throws Exception {
        mockMvc.perform(post("/api/v1/reports")
                        .header(HttpHeaders.AUTHORIZATION, TestJwt.bearer(mallory, "USER"))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(json(request(ReportCategory.USAGE_ANALYTICS, alice))))
                .andExpect(status().isAccepted())
                .andExpect(jsonPath("$.requestedBy", is(mallory)));
    }

    @Test
    public void reportTokensDoNotUnlockHealthDetails() throws Exception {
        mockMvc.perform(get("/actuator/health").header(HttpHeaders.AUTHORIZATION, TestJwt.bearer(mallory, "USER")))
                .andExpect(jsonPath("$.status").exists())
                .andExpect(jsonPath("$.components").doesNotExist());
    }

    @Test
    public void listingIsScopedToCaller() throws Exception {
        completedReportOwnedBy(alice, ReportCategory.USAGE_ANALYTICS);
        Report failed = completedReportOwnedBy(alice, ReportCategory.COLLABORATION_METRICS);
        failed.setStatus(ReportStatus.FAILED);
        reportRepository.save(failed);
        String asMallory = TestJwt.bearer(mallory, "USER");

        mockMvc.perform(get("/api/v1/reports").param("userId", alice).header(HttpHeaders.AUTHORIZATION, asMallory))
                .andExpect(status().isForbidden());
        mockMvc.perform(get("/api/v1/reports").param("status", "COMPLETED").header(HttpHeaders.AUTHORIZATION, asMallory))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.reports[*].requestedBy", everyItem(is(mallory))));
        mockMvc.perform(get("/api/v1/reports").header(HttpHeaders.AUTHORIZATION, TestJwt.bearer(alice, "USER")))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.reports", hasSize(1)))
                .andExpect(jsonPath("$.reports[0].requestedBy", is(alice)));
        mockMvc.perform(get("/api/v1/reports").param("userId", alice).header(HttpHeaders.AUTHORIZATION, TestJwt.bearer(alice, "USER")))
                .andExpect(status().isOk())
                .andExpect(jsonPath("$.reports", hasSize(2)));
    }

    @Test
    public void nonAdminCannotCreatePlatformWideReports() throws Exception {
        String asMallory = TestJwt.bearer(mallory, "USER", "EDITOR");
        for (ReportCategory category : new ReportCategory[]{
                ReportCategory.AUDIT_LOG, ReportCategory.COMPLIANCE, ReportCategory.USER_ACTIVITY,
                ReportCategory.STORAGE_SUMMARY}) {
            mockMvc.perform(post("/api/v1/reports")
                            .header(HttpHeaders.AUTHORIZATION, asMallory)
                            .contentType(MediaType.APPLICATION_JSON)
                            .content(json(request(category, alice))))
                    .andExpect(status().isForbidden());
        }
        mockMvc.perform(get("/api/v1/reports").header(HttpHeaders.AUTHORIZATION, asMallory))
                .andExpect(jsonPath("$.reports", hasSize(0)));
    }

    @Test
    public void nonAdminCannotReachAdminOnlyReportsCreatedBeforeTheRestriction() throws Exception {
        Report legacy = completedReportOwnedBy(mallory, ReportCategory.AUDIT_LOG);
        String asMallory = TestJwt.bearer(mallory, "USER");

        mockMvc.perform(get("/api/v1/reports/" + legacy.getId()).header(HttpHeaders.AUTHORIZATION, asMallory))
                .andExpect(status().isNotFound());
        mockMvc.perform(get("/api/v1/reports/" + legacy.getId() + "/download").header(HttpHeaders.AUTHORIZATION, asMallory))
                .andExpect(status().isNotFound());
        mockMvc.perform(get("/api/v1/reports").header(HttpHeaders.AUTHORIZATION, asMallory))
                .andExpect(jsonPath("$.reports", hasSize(0)));
        mockMvc.perform(delete("/api/v1/reports/" + legacy.getId()).header(HttpHeaders.AUTHORIZATION, asMallory))
                .andExpect(status().isNotFound());
        mockMvc.perform(get("/api/v1/reports/" + legacy.getId())
                        .header(HttpHeaders.AUTHORIZATION, TestJwt.bearer(mallory, "USER", "ADMIN")))
                .andExpect(status().isOk());
        mockMvc.perform(delete("/api/v1/reports/" + legacy.getId())
                        .header(HttpHeaders.AUTHORIZATION, TestJwt.bearer(mallory, "USER", "ADMIN")))
                .andExpect(status().isNoContent());
    }

    @Test
    public void adminCanCreateAuditReport() throws Exception {
        mockMvc.perform(post("/api/v1/reports")
                        .header(HttpHeaders.AUTHORIZATION, TestJwt.bearer(alice, "USER", "ADMIN"))
                        .contentType(MediaType.APPLICATION_JSON)
                        .content(json(request(ReportCategory.AUDIT_LOG, "someone-else"))))
                .andExpect(status().isAccepted())
                .andExpect(jsonPath("$.category", is("AUDIT_LOG")))
                .andExpect(jsonPath("$.requestedBy", is(alice)));
    }

    private Report completedReportOwnedBy(String owner, ReportCategory category) throws Exception {
        File file = tmp.newFile(owner + "-" + category + ".csv");
        Files.write(file.toPath(), "secret,data\n".getBytes(StandardCharsets.UTF_8));

        Report report = new Report();
        report.setReportName(category + " export for " + owner);
        report.setCategory(category);
        report.setReportType(ReportType.CSV);
        report.setRequestedBy(owner);
        report.setStatus(ReportStatus.COMPLETED);
        report.setFilePath(file.getAbsolutePath());
        report.setCreatedAt(new Date());
        report.setDateFrom(new Date(System.currentTimeMillis() - 86_400_000L));
        report.setDateTo(new Date());
        return reportRepository.save(report);
    }

    private ReportRequest request(ReportCategory category, String requestedBy) {
        ReportRequest request = new ReportRequest();
        request.setReportName("Report " + category);
        request.setCategory(category);
        request.setReportType(ReportType.CSV);
        request.setRequestedBy(requestedBy);
        return request;
    }

    private String json(Object value) throws Exception {
        return objectMapper.writeValueAsString(value);
    }
}
