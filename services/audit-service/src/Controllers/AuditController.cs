using OtterWorks.AuditService.Models;
using OtterWorks.AuditService.Security;
using OtterWorks.AuditService.Services;

namespace OtterWorks.AuditService.Controllers;

public static class AuditController
{
    public static void MapAuditEndpoints(this WebApplication app)
    {
        var group = app.MapGroup("/api/v1/audit")
            .AddEndpointFilter(RequireCaller);

        group.MapPost("/events", RecordEvent)
            .WithName("RecordAuditEvent")
            .Produces<AuditEventResponse>(StatusCodes.Status201Created)
            .Produces(StatusCodes.Status400BadRequest);

        group.MapGet("/events", QueryEvents)
            .WithName("QueryAuditEvents")
            .Produces<AuditEventPage>(StatusCodes.Status200OK);

        group.MapGet("/events/{id}", GetEvent)
            .WithName("GetAuditEvent")
            .Produces<AuditEventResponse>(StatusCodes.Status200OK)
            .Produces(StatusCodes.Status404NotFound);

        group.MapGet("/reports/user/{userId}", GetUserActivityReport)
            .WithName("GetUserActivityReport")
            .Produces<UserActivityReport>(StatusCodes.Status200OK);

        group.MapGet("/resources/{resourceId}/history", GetResourceHistory)
            .WithName("GetResourceHistory")
            .Produces<ResourceHistory>(StatusCodes.Status200OK);

        group.MapGet("/reports/compliance", GetComplianceReport)
            .WithName("GetComplianceReport")
            .Produces<ComplianceReport>(StatusCodes.Status200OK);

        group.MapGet("/export", ExportAuditLog)
            .WithName("ExportAuditLog")
            .Produces<ExportResult>(StatusCodes.Status200OK);

        group.MapPost("/archive", ArchiveOldEvents)
            .WithName("ArchiveOldEvents")
            .Produces<ArchiveResult>(StatusCodes.Status200OK);
    }

    private static async ValueTask<object?> RequireCaller(EndpointFilterInvocationContext context, EndpointFilterDelegate next)
    {
        if (CallerIdentity.FromHttpContext(context.HttpContext) is null)
            return Results.Json(new { error = "Authentication required." }, statusCode: StatusCodes.Status401Unauthorized);

        return await next(context);
    }

    private static CallerIdentity Caller(HttpContext context) =>
        CallerIdentity.FromHttpContext(context)
            ?? throw new InvalidOperationException("RequireCaller filter did not run.");

    private static IResult AdminRequired() =>
        Results.Json(new { error = "Admin role required." }, statusCode: StatusCodes.Status403Forbidden);

    private static async Task<IResult> RecordEvent(
        AuditEventRequest request,
        HttpContext httpContext,
        IAuditService auditService)
    {
        if (string.IsNullOrWhiteSpace(request.Action) ||
            string.IsNullOrWhiteSpace(request.ResourceType) ||
            string.IsNullOrWhiteSpace(request.ResourceId))
        {
            return Results.BadRequest(new { error = "Action, ResourceType, and ResourceId are required." });
        }

        // Events are always attributed to the authenticated caller, never to a body-supplied user.
        request.UserId = Caller(httpContext).UserId;

        var response = await auditService.RecordEventAsync(request);
        return Results.Created($"/api/v1/audit/events/{response.Id}", response);
    }

    private static async Task<IResult> QueryEvents(
        string? user_id,
        string? action,
        string? resource,
        string? resource_type,
        DateTime? from,
        DateTime? to,
        int? page,
        int? size,
        HttpContext httpContext,
        IAuditService auditService)
    {
        var caller = Caller(httpContext);
        if (!caller.IsAdmin)
            user_id = caller.UserId;

        var pageNumber = page ?? 1;
        var pageSize = Math.Clamp(size ?? 20, 1, 100);

        var result = await auditService.QueryEventsAsync(user_id, action, resource_type, resource, from, to, pageNumber, pageSize);
        return Results.Ok(result);
    }

    private static async Task<IResult> GetEvent(
        string id,
        HttpContext httpContext,
        IAuditService auditService)
    {
        var result = await auditService.GetEventAsync(id);
        return result is not null && Caller(httpContext).CanAccessUser(result.UserId)
            ? Results.Ok(result)
            : Results.NotFound(new { error = "Event not found." });
    }

    private static async Task<IResult> GetUserActivityReport(
        string userId,
        string? period,
        HttpContext httpContext,
        IAuditService auditService)
    {
        if (!Caller(httpContext).CanAccessUser(userId))
            return AdminRequired();

        var reportPeriod = period ?? "30d";
        var report = await auditService.GetUserActivityReportAsync(userId, reportPeriod);
        return Results.Ok(report);
    }

    private static async Task<IResult> GetResourceHistory(
        string resourceId,
        HttpContext httpContext,
        IAuditService auditService)
    {
        var caller = Caller(httpContext);
        var history = await auditService.GetResourceHistoryAsync(resourceId);
        if (!caller.IsAdmin)
        {
            history.Events = history.Events.Where(e => caller.CanAccessUser(e.UserId)).ToList();
            history.TotalEvents = history.Events.Count;
        }

        return Results.Ok(history);
    }

    private static async Task<IResult> GetComplianceReport(
        string? period,
        HttpContext httpContext,
        IAuditService auditService)
    {
        if (!Caller(httpContext).IsAdmin)
            return AdminRequired();

        var reportPeriod = period ?? "30d";
        var report = await auditService.GetComplianceReportAsync(reportPeriod);
        return Results.Ok(report);
    }

    private static async Task<IResult> ExportAuditLog(
        string? format,
        DateTime? from,
        DateTime? to,
        HttpContext httpContext,
        IAuditService auditService)
    {
        if (!Caller(httpContext).IsAdmin)
            return AdminRequired();

        var exportFormat = format ?? "json";
        var exportFrom = from ?? DateTime.UtcNow.AddDays(-30);
        var exportTo = to ?? DateTime.UtcNow;

        if (!string.Equals(exportFormat, "csv", StringComparison.OrdinalIgnoreCase) &&
            !string.Equals(exportFormat, "json", StringComparison.OrdinalIgnoreCase))
        {
            return Results.BadRequest(new { error = "Format must be 'csv' or 'json'." });
        }

        var result = await auditService.ExportAsync(exportFrom, exportTo, exportFormat);
        return Results.Ok(result);
    }

    private static async Task<IResult> ArchiveOldEvents(
        HttpContext httpContext,
        IAuditService auditService)
    {
        if (!Caller(httpContext).IsAdmin)
            return AdminRequired();

        var result = await auditService.ArchiveOldEventsAsync();
        return Results.Ok(result);
    }
}
