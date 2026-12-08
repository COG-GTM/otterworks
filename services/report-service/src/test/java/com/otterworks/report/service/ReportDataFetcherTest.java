package com.otterworks.report.service;

import com.otterworks.report.config.AppConfig;
import org.junit.Test;
import org.springframework.http.HttpStatus;
import org.springframework.web.client.HttpClientErrorException;
import org.springframework.web.client.RestTemplate;

import java.util.Date;
import java.util.List;
import java.util.Map;

import static org.junit.Assert.assertFalse;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.ArgumentMatchers.eq;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

public class ReportDataFetcherTest {

    @Test
    public void fetchAuditData_fallsBackToSampleDataWhenAuditServiceRejectsTheCall() {
        RestTemplate restTemplate = mock(RestTemplate.class);
        AppConfig appConfig = mock(AppConfig.class);
        when(appConfig.getAuditServiceUrl()).thenReturn("http://audit-service:8090");
        when(restTemplate.getForEntity(anyString(), eq(Map.class)))
                .thenThrow(new HttpClientErrorException(HttpStatus.UNAUTHORIZED));

        ReportDataFetcher fetcher = new ReportDataFetcher(restTemplate, appConfig);
        Date now = new Date();
        List<Map<String, Object>> rows = fetcher.fetchAuditData(new Date(now.getTime() - 86_400_000L), now, null);

        assertFalse(rows.isEmpty());
    }
}
