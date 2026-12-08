using System.Net;
using Amazon.DynamoDBv2;
using Amazon.DynamoDBv2.Model;
using Microsoft.AspNetCore.Hosting;
using Microsoft.AspNetCore.TestHost;
using Microsoft.Extensions.Configuration;
using Microsoft.Extensions.DependencyInjection;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Options;
using Moq;
using OtterWorks.AuditService.Config;
using OtterWorks.AuditService.Services;

namespace AuditService.Tests;

public class TenantIsolationTests
{
    private const string Tenant = "otterworks-acme";

    private readonly Mock<IAmazonDynamoDB> _mockDynamoDb = new();
    private readonly DynamoDbAuditRepository _repository;

    public TenantIsolationTests()
    {
        var options = Options.Create(new AwsSettings { DynamoDbTable = "audit", TenantId = Tenant });
        _repository = new DynamoDbAuditRepository(_mockDynamoDb.Object, options, Mock.Of<ILogger<DynamoDbAuditRepository>>());
        _mockDynamoDb
            .Setup(d => d.ScanAsync(It.IsAny<ScanRequest>(), default))
            .ReturnsAsync(new ScanResponse { Items = new(), LastEvaluatedKey = new() });
    }

    [Fact]
    public async Task SaveEventAsync_StampsDeploymentTenant()
    {
        _mockDynamoDb.Setup(d => d.PutItemAsync(It.IsAny<PutItemRequest>(), default)).ReturnsAsync(new PutItemResponse());

        await _repository.SaveEventAsync(new AuditEvent { Id = "e1", UserId = "u1", Timestamp = DateTime.UtcNow });

        _mockDynamoDb.Verify(d => d.PutItemAsync(It.Is<PutItemRequest>(r => r.Item["TenantId"].S == Tenant), default));
    }

    [Fact]
    public async Task EveryScan_IsFilteredToDeploymentTenant()
    {
        await _repository.QueryEventsAsync(null, null, null, null, null, null, 1, 20);
        await _repository.GetAllUserEventsAsync("u1");
        await _repository.GetResourceHistoryAsync("doc-1");
        await _repository.GetEventsByDateRangeAsync(DateTime.MinValue, DateTime.UtcNow);

        _mockDynamoDb.Verify(d => d.ScanAsync(It.Is<ScanRequest>(r =>
            r.FilterExpression.Contains("#tenant = :tenant") &&
            r.ExpressionAttributeNames["#tenant"] == "TenantId" &&
            r.ExpressionAttributeValues[":tenant"].S == Tenant), default), Times.Exactly(4));
    }

    [Theory]
    [InlineData("otterworks-other")]
    [InlineData(null)]
    public async Task GetEventAsync_ItemFromAnotherTenant_ReturnsNull(string? itemTenant)
    {
        var item = new Dictionary<string, AttributeValue>
        {
            ["Id"] = new AttributeValue { S = "e1" },
            ["UserId"] = new AttributeValue { S = "u1" },
        };
        if (itemTenant is not null)
            item["TenantId"] = new AttributeValue { S = itemTenant };
        _mockDynamoDb
            .Setup(d => d.GetItemAsync(It.IsAny<GetItemRequest>(), default))
            .ReturnsAsync(new GetItemResponse { Item = item });

        Assert.Null(await _repository.GetEventAsync("e1"));
    }

    [Fact]
    public async Task Request_WithTokenFromAnotherTenant_IsForbidden()
    {
        await using var factory = new AuditEndpointAuthorizationTests.AuditApiFactory().WithWebHostBuilder(b =>
            b.ConfigureTestServices(s => s.PostConfigure<AwsSettings>(o => o.TenantId = Tenant)));

        var foreign = factory.CreateClient();
        foreign.DefaultRequestHeaders.Add("X-User-ID", "mallory");
        foreign.DefaultRequestHeaders.Add("X-User-Roles", "ADMIN");
        foreign.DefaultRequestHeaders.Add("X-Tenant-ID", "otterworks-mallory");

        var local = factory.CreateClient();
        local.DefaultRequestHeaders.Add("X-User-ID", "alice");
        local.DefaultRequestHeaders.Add("X-Tenant-ID", Tenant);

        Assert.Equal(HttpStatusCode.Forbidden, (await foreign.GetAsync("/api/v1/audit/events")).StatusCode);
        Assert.Equal(HttpStatusCode.OK, (await local.GetAsync("/api/v1/audit/events")).StatusCode);
    }

    [Fact]
    public void TenantResolver_PrefersConfiguredTenantThenNamespaceFile()
    {
        var namespaceFile = Path.GetTempFileName();
        File.WriteAllText(namespaceFile, "otterworks-ns\n");
        try
        {
            var empty = new ConfigurationBuilder().Build();
            var configured = new ConfigurationBuilder()
                .AddInMemoryCollection(new Dictionary<string, string?> { [TenantResolver.TenantIdKey] = "explicit" })
                .Build();

            Assert.Equal("explicit", TenantResolver.Resolve(configured, namespaceFile));
            Assert.Equal("otterworks-ns", TenantResolver.Resolve(empty, namespaceFile));
            Assert.Equal(string.Empty, TenantResolver.Resolve(empty, namespaceFile + ".missing"));
        }
        finally
        {
            File.Delete(namespaceFile);
        }
    }
}
