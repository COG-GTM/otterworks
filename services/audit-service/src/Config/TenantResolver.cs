namespace OtterWorks.AuditService.Config;

public static class TenantResolver
{
    public const string ServiceAccountNamespacePath = "/var/run/secrets/kubernetes.io/serviceaccount/namespace";

    /// <summary>
    /// Uses the configured tenant id (Aws__TenantId) when set; otherwise the pod's
    /// Kubernetes namespace, which is unique per tenant (otterworks-&lt;id&gt;).
    /// Returns null outside Kubernetes, where the table is not shared.
    /// </summary>
    public static string? Resolve(string? configured, string namespacePath = ServiceAccountNamespacePath)
    {
        if (!string.IsNullOrWhiteSpace(configured))
            return configured.Trim();

        try
        {
            if (File.Exists(namespacePath))
            {
                var ns = File.ReadAllText(namespacePath).Trim();
                if (ns.Length > 0)
                    return ns;
            }
        }
        catch (IOException)
        {
        }
        catch (UnauthorizedAccessException)
        {
        }

        return null;
    }
}
