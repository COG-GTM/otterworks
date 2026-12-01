namespace OtterWorks.AuditService.Config;

public class AwsSettings
{
    public string Region { get; set; } = "us-east-1";
    public string? EndpointUrl { get; set; }
    public string DynamoDbTable { get; set; } = "otterworks-audit-events";
    public string S3ArchiveBucket { get; set; } = "otterworks-audit-archive";
    public string? SnsTopicArn { get; set; }
    public int ArchiveAfterDays { get; set; } = 90;

    /// <summary>
    /// Scopes every read, write and delete to one tenant when several tenants share
    /// the DynamoDB table. Defaults to the pod's Kubernetes namespace; empty means
    /// the table belongs to a single deployment.
    /// </summary>
    public string? TenantId { get; set; }
}
