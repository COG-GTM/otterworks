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
    public void fetchAuditData_fallsBackToSampleDataWhenAuditServiceRejectsRequest() {
        RestTemplate restTemplate = mock(RestTemplate.class);
        AppConfig appConfig = mock(AppConfig.class);
        when(appConfig.getAuditServiceUrl()).thenReturn("http://audit-service:8090");
        when(restTemplate.getForEntity(anyString(), eq(Map.class)))
                .thenThrow(new HttpClientErrorException(HttpStatus.UNAUTHORIZED));

        ReportDataFetcher fetcher = new ReportDataFetcher(restTemplate, appConfig);
        Date to = new Date();
        Date from = new Date(to.getTime() - 86_400_000L);

        List<Map<String, Object>> data = fetcher.fetchAuditData(from, to, null);

        assertFalse(data.isEmpty());
    }
}
