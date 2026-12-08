namespace OtterWorks.AuditService.Security;

// Caller identity as set by the API gateway from the validated JWT. The gateway strips
// any client-supplied X-User-* / X-Tenant-ID headers before setting these.
public sealed record CallerContext(string UserId, IReadOnlySet<string> Roles, string TenantId)
{
    public const string UserIdHeader = "X-User-ID";
    public const string RolesHeader = "X-User-Roles";
    public const string TenantHeader = "X-Tenant-ID";

    // `owner` is auth-service's top role, `super_admin` admin-service's (same set admin-service accepts).
    private static readonly string[] AdminRoles = { "admin", "owner", "super_admin" };

    public bool IsAdmin => AdminRoles.Any(Roles.Contains);

    public static CallerContext? FromRequest(HttpRequest request)
    {
        var userId = request.Headers[UserIdHeader].ToString().Trim();
        if (string.IsNullOrEmpty(userId))
            return null;

        var roles = request.Headers[RolesHeader].ToString()
            .Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries)
            .Select(r => r.ToLowerInvariant())
            .ToHashSet();

        return new CallerContext(userId, roles, request.Headers[TenantHeader].ToString().Trim());
    }
}
