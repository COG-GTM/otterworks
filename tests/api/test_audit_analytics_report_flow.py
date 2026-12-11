import pytest


pytestmark = pytest.mark.api_flow


AUDIT_READ_ROUTES = [
    ("/api/v1/audit/events", None),
    ("/api/v1/audit/events/any-event-id", None),
    ("/api/v1/audit/reports/user/{user_id}", None),
    ("/api/v1/audit/resources/any-resource/history", None),
    ("/api/v1/audit/reports/compliance", {"period": "30d"}),
    ("/api/v1/audit/export", {"format": "json"}),
]


def test_audit_reads_are_forbidden_for_non_admin_users(api_client):
    user = api_client.register_user("audit-flow")

    for route, params in AUDIT_READ_ROUTES:
        path = route.format(user_id=user.id)
        response = api_client.client.get(path, headers=user.auth_headers, params=params)
        assert response.status_code == 403, f"{path}: {response.status_code} {response.text}"


def test_audit_spoofed_role_header_does_not_grant_admin(api_client):
    user = api_client.register_user("audit-spoof")

    response = api_client.client.get(
        "/api/v1/audit/events",
        headers={**user.auth_headers, "X-User-Roles": "ADMIN", "X-User-ID": "someone-else"},
    )
    assert response.status_code == 403, response.text


def test_audit_events_cannot_be_created_or_archived_by_clients(api_client):
    user = api_client.register_user("audit-write")

    create_response = api_client.client.post(
        "/api/v1/audit/events",
        headers=user.auth_headers,
        json={
            "userId": "another-user",
            "action": "delete",
            "resourceType": "document",
            "resourceId": f"resource-{api_client.run_id}",
        },
    )
    assert create_response.status_code in {404, 405}, create_response.text

    archive_response = api_client.client.post("/api/v1/audit/archive", headers=user.auth_headers)
    assert archive_response.status_code in {404, 405}, archive_response.text
