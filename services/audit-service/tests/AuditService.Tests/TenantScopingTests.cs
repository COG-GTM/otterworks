using Amazon.DynamoDBv2;
using Amazon.DynamoDBv2.Model;
using Microsoft.Extensions.Logging;
using Microsoft.Extensions.Options;
using Moq;
using OtterWorks.AuditService.Config;
using OtterWorks.AuditService.Services;

namespace AuditService.Tests;

public class TenantScopingTests
{
    private readonly Mock<IAmazonDynamoDB> _dynamoDb = new();

    private DynamoDbAuditRepository Repository(string? tenantId) => new(
        _dynamoDb.Object,
        Options.Create(new AwsSettings { DynamoDbTable = "shared-audit", TenantId = tenantId }),
        new Mock<ILogger<DynamoDbAuditRepository>>().Object);

    private void SetupEmptyScan() =>
        _dynamoDb.Setup(d => d.ScanAsync(It.IsAny<ScanRequest>(), default))
            .ReturnsAsync(new ScanResponse { Items = new List<Dictionary<string, AttributeValue>>() });

    private static bool ScopedTo(ScanRequest req, string tenant) =>
        req.FilterExpression.Contains("#tenant = :tenant") &&
        req.ExpressionAttributeNames["#tenant"] == "TenantId" &&
        req.ExpressionAttributeValues[":tenant"].S == tenant;

    [Fact]
    public async Task SaveEvent_StampsTenant()
    {
        _dynamoDb.Setup(d => d.PutItemAsync(It.IsAny<PutItemRequest>(), default)).ReturnsAsync(new PutItemResponse());

        await Repository("otterworks-acme").SaveEventAsync(new AuditEvent { Id = "e1", UserId = "u1", Timestamp = DateTime.UtcNow });

        _dynamoDb.Verify(d => d.PutItemAsync(It.Is<PutItemRequest>(r => r.Item["TenantId"].S == "otterworks-acme"), default), Times.Once);
    }

    [Fact]
    public async Task EveryScan_IsScopedToTenant()
    {
        SetupEmptyScan();
        var repo = Repository("otterworks-acme");

        await repo.QueryEventsAsync(null, null, null, null, null, null, 1, 20);
        await repo.GetAllUserEventsAsync("u1");
        await repo.GetResourceHistoryAsync("r1");
        await repo.GetEventsByDateRangeAsync(DateTime.MinValue, DateTime.UtcNow);

        _dynamoDb.Verify(d => d.ScanAsync(It.Is<ScanRequest>(r => ScopedTo(r, "otterworks-acme")), default), Times.Exactly(4));
        _dynamoDb.Verify(d => d.ScanAsync(It.Is<ScanRequest>(r => !ScopedTo(r, "otterworks-acme")), default), Times.Never);
    }

    [Fact]
    public async Task GetEvent_FromAnotherTenant_ReturnsNull()
    {
        _dynamoDb.Setup(d => d.GetItemAsync(It.IsAny<GetItemRequest>(), default)).ReturnsAsync(new GetItemResponse
        {
            Item = new Dictionary<string, AttributeValue>
            {
                ["id"] = new() { S = "e1" },
                ["UserId"] = new() { S = "u1" },
                ["TenantId"] = new() { S = "otterworks-other" },
            },
        });

        Assert.Null(await Repository("otterworks-acme").GetEventAsync("e1"));
        Assert.NotNull(await Repository("otterworks-other").GetEventAsync("e1"));
    }

    [Fact]
    public async Task WithoutTenant_ScansAreUnscoped()
    {
        SetupEmptyScan();

        await Repository(null).QueryEventsAsync(null, null, null, null, null, null, 1, 20);

        _dynamoDb.Verify(d => d.ScanAsync(It.Is<ScanRequest>(r => r.FilterExpression == null), default), Times.Once);
    }

    [Fact]
    public void TenantResolver_PrefersConfigured_ThenNamespaceFile()
    {
        var nsFile = Path.GetTempFileName();
        try
        {
            File.WriteAllText(nsFile, "otterworks-acme\n");

            Assert.Equal("configured", TenantResolver.Resolve(" configured ", nsFile));
            Assert.Equal("otterworks-acme", TenantResolver.Resolve(null, nsFile));
            Assert.Null(TenantResolver.Resolve(null, nsFile + ".missing"));
        }
        finally
        {
            File.Delete(nsFile);
        }
    }
}
