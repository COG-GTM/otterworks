namespace OtterWorks.AuditService.Config;

public static class TenantResolver
{
    public const string TenantIdKey = "OTTERWORKS_TENANT_ID";
    public const string KubernetesNamespaceFile = "/var/run/secrets/kubernetes.io/serviceaccount/namespace";

    // The tenant comes from the deployment, never from the request: an explicit
    // OTTERWORKS_TENANT_ID, else the pod's Kubernetes namespace (otterworks-<id>).
    // Empty outside Kubernetes (local docker-compose), which leaves data unscoped.
    public static string Resolve(IConfiguration configuration, string namespaceFile = KubernetesNamespaceFile)
    {
        var configured = configuration[TenantIdKey];
        if (!string.IsNullOrWhiteSpace(configured))
            return configured.Trim();

        return File.Exists(namespaceFile) ? File.ReadAllText(namespaceFile).Trim() : string.Empty;
    }
}
