using System.Net;
using System.Net.Http.Json;
using Microsoft.AspNetCore.Builder;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.TestHost;
using Microsoft.Extensions.DependencyInjection;
using Moq;
using OtterWorks.AuditService.Controllers;
using OtterWorks.AuditService.Models;
using OtterWorks.AuditService.Services;

namespace AuditService.Tests;

public class AuditControllerAuthorizationTests : IAsyncLifetime
{
    private readonly Mock<IAuditService> _mockService = new();
    private WebApplication _app = null!;
    private HttpClient _client = null!;

    public async Task InitializeAsync()
    {
        _mockService
            .Setup(s => s.QueryEventsAsync(It.IsAny<string?>(), It.IsAny<string?>(), It.IsAny<string?>(), It.IsAny<string?>(),
                It.IsAny<DateTime?>(), It.IsAny<DateTime?>(), It.IsAny<int>(), It.IsAny<int>()))
            .ReturnsAsync(new AuditEventPage());
        _mockService
            .Setup(s => s.ExportAsync(It.IsAny<DateTime>(), It.IsAny<DateTime>(), It.IsAny<string>()))
            .ReturnsAsync(new ExportResult());

        var builder = WebApplication.CreateBuilder();
        builder.WebHost.UseTestServer();
        builder.Services.AddSingleton(_mockService.Object);
        _app = builder.Build();
        _app.MapAuditEndpoints();
        await _app.StartAsync();
        _client = _app.GetTestClient();
    }

    public async Task DisposeAsync()
    {
        _client.Dispose();
        await _app.DisposeAsync();
    }

    private HttpRequestMessage Request(HttpMethod method, string path, string? userId, string? roles)
    {
        var request = new HttpRequestMessage(method, path);
        if (userId is not null)
            request.Headers.Add("X-User-ID", userId);
        if (roles is not null)
            request.Headers.Add("X-User-Roles", roles);
        return request;
    }

    [Theory]
    [InlineData("/api/v1/audit/events?user_id=victim")]
    [InlineData("/api/v1/audit/events/some-event")]
    [InlineData("/api/v1/audit/reports/user/victim")]
    [InlineData("/api/v1/audit/resources/doc-1/history")]
    [InlineData("/api/v1/audit/reports/compliance")]
    [InlineData("/api/v1/audit/export?format=json")]
    public async Task ReadEndpoints_RejectNonAdminUser(string path)
    {
        var response = await _client.SendAsync(Request(HttpMethod.Get, path, "mallory", "USER"));

        Assert.Equal(HttpStatusCode.Forbidden, response.StatusCode);
        _mockService.VerifyNoOtherCalls();
    }

    [Fact]
    public async Task ReadEndpoints_RejectRequestWithoutGatewayIdentity()
    {
        var response = await _client.SendAsync(Request(HttpMethod.Get, "/api/v1/audit/events", null, "ADMIN"));

        Assert.Equal(HttpStatusCode.Unauthorized, response.StatusCode);
        _mockService.VerifyNoOtherCalls();
    }

    [Fact]
    public async Task QueryEvents_AllowsAdmin()
    {
        var response = await _client.SendAsync(Request(HttpMethod.Get, "/api/v1/audit/events?user_id=alice", "admin-1", "USER,ADMIN"));

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        _mockService.Verify(s => s.QueryEventsAsync("alice", null, null, null, null, null, 1, 20), Times.Once);
    }

    [Fact]
    public async Task Export_AllowsAdmin()
    {
        var response = await _client.SendAsync(Request(HttpMethod.Get, "/api/v1/audit/export?format=csv", "admin-1", "ADMIN"));

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
    }

    [Theory]
    [InlineData("USER")]
    [InlineData("ADMIN")]
    public async Task ClientCannotCreateAuditEvents(string roles)
    {
        var request = Request(HttpMethod.Post, "/api/v1/audit/events", "mallory", roles);
        request.Content = JsonContent.Create(new AuditEventRequest
        {
            UserId = "alice",
            Action = "delete",
            ResourceType = "document",
            ResourceId = "doc-1",
        });

        var response = await _client.SendAsync(request);

        Assert.True(response.StatusCode is HttpStatusCode.MethodNotAllowed or HttpStatusCode.NotFound,
            $"expected 405/404, got {(int)response.StatusCode}");
        _mockService.Verify(s => s.RecordEventAsync(It.IsAny<AuditEventRequest>()), Times.Never);
    }

    [Theory]
    [InlineData("USER")]
    [InlineData("ADMIN")]
    public async Task ClientCannotArchiveAndDeleteAuditEvents(string roles)
    {
        var response = await _client.SendAsync(Request(HttpMethod.Post, "/api/v1/audit/archive", "mallory", roles));

        Assert.True(response.StatusCode is HttpStatusCode.MethodNotAllowed or HttpStatusCode.NotFound,
            $"expected 405/404, got {(int)response.StatusCode}");
        _mockService.Verify(s => s.ArchiveOldEventsAsync(), Times.Never);
    }
}
