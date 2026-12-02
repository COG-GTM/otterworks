namespace OtterWorks.AuditService.Config;

public class AwsSettings
{
    public string Region { get; set; } = "us-east-1";
    public string? EndpointUrl { get; set; }
    public string DynamoDbTable { get; set; } = "otterworks-audit-events";
    public string S3ArchiveBucket { get; set; } = "otterworks-audit-archive";

    // Prefix for every archive/export key (e.g. "tenants/<id>/" on a demo
    // tenant, whose IAM role only allows keys under it).
    public string S3KeyPrefix { get; set; } = string.Empty;
    public string? SnsTopicArn { get; set; }
    public int ArchiveAfterDays { get; set; } = 90;
}
