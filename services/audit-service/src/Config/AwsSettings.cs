namespace OtterWorks.AuditService.Config;

public class AwsSettings
{
    public const string ServiceAccountNamespaceFile = "/var/run/secrets/kubernetes.io/serviceaccount/namespace";

    public string Region { get; set; } = "us-east-1";
    public string? EndpointUrl { get; set; }
    public string DynamoDbTable { get; set; } = "otterworks-audit-events";
    public string S3ArchiveBucket { get; set; } = "otterworks-audit-archive";
    public string? SnsTopicArn { get; set; }
    public int ArchiveAfterDays { get; set; } = 90;

    // Tenants share one DynamoDB table and S3 bucket; every item and object is scoped by this id.
    public string TenantId { get; set; } = string.Empty;

    public static string ResolveTenantId(string? configured, string? podNamespace, string namespaceFile)
    {
        if (!string.IsNullOrWhiteSpace(configured))
            return configured.Trim();
        if (!string.IsNullOrWhiteSpace(podNamespace))
            return podNamespace.Trim();
        if (File.Exists(namespaceFile))
        {
            var ns = File.ReadAllText(namespaceFile).Trim();
            if (ns.Length > 0)
                return ns;
        }
        return "default";
    }
}
