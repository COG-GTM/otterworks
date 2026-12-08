namespace OtterWorks.AuditService.Config;

public class AwsSettings
{
    public string Region { get; set; } = "us-east-1";
    public string? EndpointUrl { get; set; }
    public string DynamoDbTable { get; set; } = "otterworks-audit-events";
    public string S3ArchiveBucket { get; set; } = "otterworks-audit-archive";

    // Prepended to every archive/export key (e.g. "tenants/<id>/"). A demo
    // tenant's IRSA role can only write under its own prefix of the bucket.
    public string S3KeyPrefix { get; set; } = string.Empty;
    public string? SnsTopicArn { get; set; }
    public int ArchiveAfterDays { get; set; } = 90;
}
