using System.Net;
using System.Net.Http.Json;
using System.Text.Json;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.Mvc.Testing;
using Microsoft.AspNetCore.TestHost;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.DependencyInjection.Extensions;
using Microsoft.Extensions.Hosting;
using Moq;
using OtterWorks.AuditService.Models;
using OtterWorks.AuditService.Services;

namespace AuditService.Tests;

public class AuditEndpointAuthorizationTests : IClassFixture<AuditEndpointAuthorizationTests.AuditApiFactory>
{
    private const string Alice = "alice";
    private const string Mallory = "mallory";
    private const string AdminUser = "audit-admin";

    private readonly AuditApiFactory _factory;

    public AuditEndpointAuthorizationTests(AuditApiFactory factory)
    {
        _factory = factory;
        _factory.Archiver.Reset();
        _factory.Repository.Events.Clear();
        _factory.Repository.Events.Add(new AuditEvent
        {
            Id = "alice-event", UserId = Alice, Action = "file.shared", ResourceType = "file",
            ResourceId = "shared-doc", IpAddress = "10.0.0.7", Timestamp = DateTime.UtcNow.AddMinutes(-5),
        });
        _factory.Repository.Events.Add(new AuditEvent
        {
            Id = "mallory-event", UserId = Mallory, Action = "file.viewed", ResourceType = "file",
            ResourceId = "shared-doc", Timestamp = DateTime.UtcNow.AddMinutes(-1),
        });
    }

    [Fact]
    public async Task Request_WithoutGatewayIdentity_IsRejected()
    {
        var response = await _factory.CreateClient().GetAsync("/api/v1/audit/events");

        Assert.Equal(HttpStatusCode.Unauthorized, response.StatusCode);
    }

    [Fact]
    public async Task QueryEvents_NonAdminFilteringByAnotherUser_OnlySeesOwnEvents()
    {
        var response = await Client(Mallory, "USER").GetAsync($"/api/v1/audit/events?user_id={Alice}");

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
        var page = await response.Content.ReadFromJsonAsync<JsonElement>();
        var userIds = page.GetProperty("events").EnumerateArray().Select(e => e.GetProperty("userId").GetString()).ToList();
        Assert.NotEmpty(userIds);
        Assert.All(userIds, id => Assert.Equal(Mallory, id));
    }

    [Fact]
    public async Task QueryEvents_Admin_SeesAllUsers()
    {
        var response = await Client(AdminUser, "ADMIN").GetAsync("/api/v1/audit/events");

        var page = await response.Content.ReadFromJsonAsync<JsonElement>();
        Assert.Equal(2, page.GetProperty("total").GetInt32());
    }

    [Fact]
    public async Task GetEvent_OwnedByAnotherUser_IsNotFound()
    {
        var response = await Client(Mallory, "USER").GetAsync("/api/v1/audit/events/alice-event");

        Assert.Equal(HttpStatusCode.NotFound, response.StatusCode);
    }

    [Fact]
    public async Task UserActivityReport_ForAnotherUser_IsForbidden()
    {
        var other = await Client(Mallory, "USER").GetAsync($"/api/v1/audit/reports/user/{Alice}");
        var own = await Client(Mallory, "USER").GetAsync($"/api/v1/audit/reports/user/{Mallory}");

        Assert.Equal(HttpStatusCode.Forbidden, other.StatusCode);
        Assert.Equal(HttpStatusCode.OK, own.StatusCode);
    }

    [Fact]
    public async Task ResourceHistory_NonAdmin_OnlyContainsOwnEvents()
    {
        var response = await Client(Mallory, "USER").GetAsync("/api/v1/audit/resources/shared-doc/history");

        var history = await response.Content.ReadFromJsonAsync<JsonElement>();
        Assert.Equal(1, history.GetProperty("totalEvents").GetInt32());
        Assert.Equal(Mallory, history.GetProperty("events")[0].GetProperty("userId").GetString());
    }

    [Theory]
    [InlineData("GET", "/api/v1/audit/reports/compliance")]
    [InlineData("GET", "/api/v1/audit/export?format=json")]
    [InlineData("POST", "/api/v1/audit/archive")]
    public async Task PrivilegedEndpoints_NonAdmin_AreForbidden(string method, string url)
    {
        var response = await Client(Mallory, "USER", "EDITOR").SendAsync(new HttpRequestMessage(new HttpMethod(method), url));

        Assert.Equal(HttpStatusCode.Forbidden, response.StatusCode);
        _factory.Archiver.Verify(a => a.ArchiveOldEventsAsync(It.IsAny<DateTime>()), Times.Never);
    }

    [Fact]
    public async Task Archive_Admin_IsAllowed()
    {
        _factory.Archiver
            .Setup(a => a.ArchiveOldEventsAsync(It.IsAny<DateTime>()))
            .ReturnsAsync(new ArchiveResult { ArchivedCount = 0 });

        var response = await Client(AdminUser, "OWNER").PostAsync("/api/v1/audit/archive", null);

        Assert.Equal(HttpStatusCode.OK, response.StatusCode);
    }

    [Fact]
    public async Task ComplianceAndExport_Admin_AreAllowedAndExportFormatIsValidated()
    {
        _factory.Archiver
            .Setup(a => a.ExportAsync(It.IsAny<DateTime>(), It.IsAny<DateTime>(), "json"))
            .ReturnsAsync(new ExportResult());
        var admin = Client(AdminUser, "ADMIN");

        Assert.Equal(HttpStatusCode.OK, (await admin.GetAsync("/api/v1/audit/reports/compliance")).StatusCode);
        Assert.Equal(HttpStatusCode.OK, (await admin.GetAsync("/api/v1/audit/export?format=json")).StatusCode);
        Assert.Equal(HttpStatusCode.BadRequest, (await admin.GetAsync("/api/v1/audit/export?format=xml")).StatusCode);
    }

    [Fact]
    public async Task RecordEvent_RecordsCallerNotBodyUserId()
    {
        var response = await Client(Mallory, "USER").PostAsJsonAsync("/api/v1/audit/events", new
        {
            userId = Alice,
            action = "file.deleted",
            resourceType = "file",
            resourceId = "payroll.xlsx",
        });

        Assert.Equal(HttpStatusCode.Created, response.StatusCode);
        var stored = Assert.Single(_factory.Repository.Events, e => e.ResourceId == "payroll.xlsx");
        Assert.Equal(Mallory, stored.UserId);
    }

    private HttpClient Client(string userId, params string[] roles)
    {
        var client = _factory.CreateClient();
        client.DefaultRequestHeaders.Add("X-User-ID", userId);
        client.DefaultRequestHeaders.Add("X-User-Roles", string.Join(",", roles));
        return client;
    }

    public sealed class AuditApiFactory : WebApplicationFactory<Program>
    {
        public InMemoryAuditRepository Repository { get; } = new();

        public Mock<IAuditArchiver> Archiver { get; } = new();

        protected override void ConfigureWebHost(IWebHostBuilder builder)
        {
            builder.ConfigureTestServices(services =>
            {
                services.RemoveAll<IHostedService>();
                services.AddSingleton<IAuditRepository>(Repository);
                services.AddSingleton(Archiver.Object);
            });
        }
    }
}

public sealed class InMemoryAuditRepository : IAuditRepository
{
    public List<AuditEvent> Events { get; } = new();

    public Task SaveEventAsync(AuditEvent auditEvent)
    {
        Events.Add(auditEvent);
        return Task.CompletedTask;
    }

    public Task<AuditEvent?> GetEventAsync(string id) => Task.FromResult(Events.FirstOrDefault(e => e.Id == id));

    public Task<AuditEventPage> QueryEventsAsync(
        string? userId, string? action, string? resourceType, string? resourceId,
        DateTime? from, DateTime? to, int page, int pageSize)
    {
        var matches = Events.Where(e => string.IsNullOrEmpty(userId) || e.UserId == userId).ToList();
        return Task.FromResult(new AuditEventPage
        {
            Events = matches.Skip((page - 1) * pageSize).Take(pageSize).ToList(),
            Total = matches.Count,
            Page = page,
            PageSize = pageSize,
        });
    }

    public Task<List<AuditEvent>> GetAllUserEventsAsync(string userId) =>
        Task.FromResult(Events.Where(e => e.UserId == userId).ToList());

    public Task<List<AuditEvent>> GetResourceHistoryAsync(string resourceId) =>
        Task.FromResult(Events.Where(e => e.ResourceId == resourceId).ToList());

    public Task<List<AuditEvent>> GetEventsByDateRangeAsync(DateTime from, DateTime to) =>
        Task.FromResult(Events.Where(e => e.Timestamp >= from && e.Timestamp <= to).ToList());

    public Task<int> DeleteEventsAsync(IEnumerable<string> eventIds) =>
        Task.FromResult(Events.RemoveAll(e => eventIds.Contains(e.Id)));
}
