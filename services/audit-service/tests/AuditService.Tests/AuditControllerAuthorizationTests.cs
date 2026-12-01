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

public sealed class AuditControllerAuthorizationTests : IAsyncLifetime
{
    private const string Caller = "user-mallory";
    private const string Victim = "user-alice";

    private readonly Mock<IAuditService> _service = new();
    private WebApplication _app = null!;
    private HttpClient _client = null!;

    public async Task InitializeAsync()
    {
        var builder = WebApplication.CreateBuilder();
        builder.WebHost.UseTestServer();
        builder.Services.AddSingleton(_service.Object);
        _app = builder.Build();
        _app.MapAuditEndpoints();
        await _app.StartAsync();
        _client = _app.GetTestClient();

        _service
            .Setup(s => s.QueryEventsAsync(It.IsAny<string?>(), It.IsAny<string?>(), It.IsAny<string?>(), It.IsAny<string?>(),
                It.IsAny<DateTime?>(), It.IsAny<DateTime?>(), It.IsAny<int>(), It.IsAny<int>()))
            .ReturnsAsync(new AuditEventPage());
        _service
            .Setup(s => s.RecordEventAsync(It.IsAny<AuditEventRequest>()))
            .ReturnsAsync((AuditEventRequest r) => new AuditEventResponse { Id = "evt-1", UserId = r.UserId });
        _service
            .Setup(s => s.ArchiveOldEventsAsync())
            .ReturnsAsync(new ArchiveResult());
    }

    public async Task DisposeAsync()
    {
        _client.Dispose();
        await _app.DisposeAsync();
    }

    private HttpRequestMessage Request(HttpMethod method, string path, string? userId = Caller, string? roles = "USER")
    {
        var request = new HttpRequestMessage(method, path);
        if (userId is not null)
            request.Headers.Add("X-User-ID", userId);
        if (roles is not null)
            request.Headers.Add("X-User-Roles", roles);
        return request;
    }

    [Theory]
    [InlineData("GET", "/api/v1/audit/events")]
    [InlineData("GET", "/api/v1/audit/events/evt-1")]
    [InlineData("GET", "/api/v1/audit/reports/compliance")]
    [InlineData("GET", "/api/v1/audit/export")]
    [InlineData("POST", "/api/v1/audit/archive")]
    public async Task RequestsWithoutCallerIdentity_AreRejected(string method, string path)
    {
        var response = await _client.SendAsync(Request(new HttpMethod(method), path, userId: null, roles: null));

        Assert.Equal(HttpStatusCode.Unauthorized, response.StatusCode);
        _service.Verify(s => s.ArchiveOldEventsAsync(), Times.Never);
    }

    [Fact]
    public async Task QueryEvents_NonAdmin_IsScopedToCaller()
    {
        var response = await _client.SendAsync(Request(HttpMethod.Get, $"/api/v1/audit/events?user_id={Victim}"));

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        _service.Verify(s => s.QueryEventsAsync(Caller, null, null, null, null, null, 1, 20), Times.Once);
        _service.Verify(s => s.QueryEventsAsync(Victim, It.IsAny<string?>(), It.IsAny<string?>(), It.IsAny<string?>(),
            It.IsAny<DateTime?>(), It.IsAny<DateTime?>(), It.IsAny<int>(), It.IsAny<int>()), Times.Never);
    }

    [Fact]
    public async Task QueryEvents_NonAdminWithoutFilter_IsScopedToCaller()
    {
        await _client.SendAsync(Request(HttpMethod.Get, "/api/v1/audit/events"));

        _service.Verify(s => s.QueryEventsAsync(Caller, null, null, null, null, null, 1, 20), Times.Once);
    }

    [Theory]
    [InlineData("ADMIN")]
    [InlineData("USER,OWNER")]
    [InlineData("super_admin")]
    public async Task QueryEvents_Admin_MayFilterAnyUser(string roles)
    {
        var response = await _client.SendAsync(Request(HttpMethod.Get, $"/api/v1/audit/events?user_id={Victim}", roles: roles));

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        _service.Verify(s => s.QueryEventsAsync(Victim, null, null, null, null, null, 1, 20), Times.Once);
    }

    [Theory]
    [InlineData("GET", "/api/v1/audit/reports/compliance")]
    [InlineData("GET", "/api/v1/audit/export")]
    [InlineData("POST", "/api/v1/audit/archive")]
    [InlineData("GET", "/api/v1/audit/reports/user/user-alice")]
    public async Task AdminOnlyEndpoints_RejectNonAdmin(string method, string path)
    {
        var response = await _client.SendAsync(Request(new HttpMethod(method), path));

        Assert.Equal(HttpStatusCode.Forbidden, response.StatusCode);
        _service.Verify(s => s.ArchiveOldEventsAsync(), Times.Never);
        _service.Verify(s => s.ExportAsync(It.IsAny<DateTime>(), It.IsAny<DateTime>(), It.IsAny<string>()), Times.Never);
        _service.Verify(s => s.GetComplianceReportAsync(It.IsAny<string>()), Times.Never);
        _service.Verify(s => s.GetUserActivityReportAsync(It.IsAny<string>(), It.IsAny<string>()), Times.Never);
    }

    [Fact]
    public async Task ArchiveOldEvents_Admin_IsAllowed()
    {
        var response = await _client.SendAsync(Request(HttpMethod.Post, "/api/v1/audit/archive", roles: "ADMIN"));

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        _service.Verify(s => s.ArchiveOldEventsAsync(), Times.Once);
    }

    [Fact]
    public async Task UserActivityReport_ForSelf_IsAllowed()
    {
        _service.Setup(s => s.GetUserActivityReportAsync(Caller, "30d")).ReturnsAsync(new UserActivityReport { UserId = Caller });

        var response = await _client.SendAsync(Request(HttpMethod.Get, $"/api/v1/audit/reports/user/{Caller}"));

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
    }

    [Fact]
    public async Task RecordEvent_AttributesEventToCaller_NotBodyUserId()
    {
        var request = Request(HttpMethod.Post, "/api/v1/audit/events");
        request.Content = JsonContent.Create(new
        {
            userId = Victim,
            action = "delete",
            resourceType = "file",
            resourceId = "file-1",
        });

        var response = await _client.SendAsync(request);

        Assert.Equal(HttpStatusCode.Created, response.StatusCode);
        _service.Verify(s => s.RecordEventAsync(It.Is<AuditEventRequest>(r => r.UserId == Caller)), Times.Once);
        _service.Verify(s => s.RecordEventAsync(It.Is<AuditEventRequest>(r => r.UserId == Victim)), Times.Never);
    }

    [Fact]
    public async Task GetEvent_OwnedByAnotherUser_IsNotFoundForNonAdmin()
    {
        _service.Setup(s => s.GetEventAsync("evt-1")).ReturnsAsync(new AuditEventResponse { Id = "evt-1", UserId = Victim });

        var asUser = await _client.SendAsync(Request(HttpMethod.Get, "/api/v1/audit/events/evt-1"));
        var asAdmin = await _client.SendAsync(Request(HttpMethod.Get, "/api/v1/audit/events/evt-1", roles: "ADMIN"));

        Assert.Equal(HttpStatusCode.NotFound, asUser.StatusCode);
        Assert.Equal(HttpStatusCode.OK, asAdmin.StatusCode);
    }

    [Fact]
    public async Task ResourceHistory_NonAdmin_SeesOnlyOwnEvents()
    {
        _service.Setup(s => s.GetResourceHistoryAsync("file-1")).ReturnsAsync(() => new ResourceHistory
        {
            ResourceId = "file-1",
            TotalEvents = 2,
            Events = new List<AuditEventResponse>
            {
                new() { Id = "a", UserId = Caller },
                new() { Id = "b", UserId = Victim },
            },
        });

        var history = await (await _client.SendAsync(Request(HttpMethod.Get, "/api/v1/audit/resources/file-1/history")))
            .Content.ReadFromJsonAsync<ResourceHistory>();

        Assert.NotNull(history);
        Assert.Equal(1, history!.TotalEvents);
        Assert.All(history.Events, e => Assert.Equal(Caller, e.UserId));
    }
}
