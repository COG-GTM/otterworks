namespace OtterWorks.AuditService.Security;

/// <summary>
/// The caller as identified by the API gateway, which derives X-User-ID and
/// X-User-Roles from the validated JWT and strips any client-supplied values.
/// </summary>
public sealed class CallerIdentity
{
    public const string UserIdHeader = "X-User-ID";
    public const string RolesHeader = "X-User-Roles";

    // auth-service's top role is OWNER; admin-service also recognizes SUPER_ADMIN.
    private static readonly HashSet<string> AdminRoles = new(StringComparer.OrdinalIgnoreCase)
    {
        "admin", "super_admin", "owner",
    };

    public string UserId { get; }
    public IReadOnlyCollection<string> Roles { get; }
    public bool IsAdmin => Roles.Any(AdminRoles.Contains);

    public CallerIdentity(string userId, IEnumerable<string> roles)
    {
        UserId = userId;
        Roles = roles.ToArray();
    }

    public static CallerIdentity? FromHttpContext(HttpContext context)
    {
        var userId = context.Request.Headers[UserIdHeader].ToString().Trim();
        if (string.IsNullOrEmpty(userId))
            return null;

        var roles = context.Request.Headers[RolesHeader]
            .SelectMany(v => (v ?? string.Empty).Split(',', StringSplitOptions.RemoveEmptyEntries | StringSplitOptions.TrimEntries));

        return new CallerIdentity(userId, roles);
    }

    public bool CanAccessUser(string? userId) =>
        IsAdmin || string.Equals(userId, UserId, StringComparison.Ordinal);
}
