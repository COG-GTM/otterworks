import pytest


pytestmark = pytest.mark.api_flow


def test_file_folder_upload_lifecycle_share_and_download(api_client):
    owner = api_client.register_user("file-owner")
    collaborator = api_client.register_user("file-collaborator")

    folder_response = api_client.client.post(
        "/api/v1/folders",
        headers=owner.auth_headers,
        json={"name": f"Flow Folder {api_client.run_id}", "owner_id": owner.id},
    )
    api_client.assert_gateway_route_available(folder_response, "/api/v1/folders")
    assert folder_response.status_code == 201, folder_response.text
    folder = folder_response.json()
    api_client.created_folders.append(folder["id"])

    upload_response = api_client.client.post(
        "/api/v1/files/upload",
        headers=owner.auth_headers,
        files={"file": ("flow.txt", b"hello file flow", "text/plain")},
        data={"folder_id": folder["id"]},
    )
    assert upload_response.status_code == 201, upload_response.text
    file_metadata = upload_response.json()["file"]
    file_id = file_metadata["id"]
    api_client.created_files.append(file_id)
    assert file_metadata["owner_id"] == owner.id
    assert file_metadata["folder_id"] == folder["id"]
    assert file_metadata["version"] == 1

    list_response = api_client.client.get(
        "/api/v1/files",
        headers=owner.auth_headers,
        params={"owner_id": owner.id, "page": 1, "page_size": 10},
    )
    assert list_response.status_code == 200, list_response.text
    assert any(item["id"] == file_id for item in list_response.json()["files"])

    get_response = api_client.client.get(f"/api/v1/files/{file_id}", headers=owner.auth_headers)
    assert get_response.status_code == 200, get_response.text
    assert get_response.json()["id"] == file_id

    download_response = api_client.client.get(
        f"/api/v1/files/{file_id}/download",
        headers=owner.auth_headers,
    )
    assert download_response.status_code == 200, download_response.text
    assert download_response.json()["url"]

    versions_response = api_client.client.get(
        f"/api/v1/files/{file_id}/versions",
        headers=owner.auth_headers,
    )
    assert versions_response.status_code == 200, versions_response.text
    assert versions_response.json()["versions"][0]["version"] == 1

    share_response = api_client.client.post(
        f"/api/v1/files/{file_id}/share",
        headers=owner.auth_headers,
        json={
            "shared_with": collaborator.id,
            "permission": "viewer",
            "shared_by": owner.id,
        },
    )
    assert share_response.status_code == 201, share_response.text
    assert share_response.json()["share"]["shared_with"] == collaborator.id

    trash_response = api_client.client.post(f"/api/v1/files/{file_id}/trash", headers=owner.auth_headers)
    assert trash_response.status_code == 200, trash_response.text
    assert trash_response.json()["is_trashed"] is True

    restore_response = api_client.client.post(f"/api/v1/files/{file_id}/restore", headers=owner.auth_headers)
    assert restore_response.status_code == 200, restore_response.text
    assert restore_response.json()["is_trashed"] is False

    move_response = api_client.client.put(
        f"/api/v1/files/{file_id}/move",
        headers=owner.auth_headers,
        json={"folder_id": None},
    )
    assert move_response.status_code == 200, move_response.text
    assert move_response.json()["folder_id"] is None

    delete_file_response = api_client.client.delete(f"/api/v1/files/{file_id}", headers=owner.auth_headers)
    assert delete_file_response.status_code == 204, delete_file_response.text
    api_client.created_files.remove(file_id)

    deleted_get_response = api_client.client.get(f"/api/v1/files/{file_id}", headers=owner.auth_headers)
    assert deleted_get_response.status_code == 404

    delete_folder_response = api_client.client.delete(
        f"/api/v1/folders/{folder['id']}",
        headers=owner.auth_headers,
    )
    assert delete_folder_response.status_code == 204, delete_folder_response.text
    api_client.created_folders.remove(folder["id"])


@pytest.mark.gap_revealer
def test_file_validation_and_route_gaps(api_client):
    owner = api_client.register_user("file-validation")

    empty_upload_response = api_client.client.post(
        "/api/v1/files/upload",
        headers=owner.auth_headers,
        files={"file": ("empty.txt", b"", "text/plain")},
    )
    assert empty_upload_response.status_code in {400, 422}

    missing_owner_upload = api_client.client.post(
        "/api/v1/files/upload",
        files={"file": ("no-owner.txt", b"body", "text/plain")},
    )
    assert missing_owner_upload.status_code in {400, 401, 403}

    invalid_file_id = api_client.client.get("/api/v1/files/not-a-uuid", headers=owner.auth_headers)
    assert invalid_file_id.status_code in {400, 422}

    folder_route_response = api_client.client.post(
        "/api/v1/folders",
        headers=owner.auth_headers,
        json={"name": "route probe", "owner_id": owner.id},
    )
    api_client.assert_gateway_route_available(folder_route_response, "/api/v1/folders")


def test_file_and_folder_endpoints_enforce_caller_ownership(api_client):
    owner = api_client.register_user("file-authz-owner")
    attacker = api_client.register_user("file-authz-attacker")
    viewer = api_client.register_user("file-authz-viewer")

    folder_response = api_client.client.post(
        "/api/v1/folders",
        headers=owner.auth_headers,
        json={"name": f"Private Folder {api_client.run_id}"},
    )
    assert folder_response.status_code == 201, folder_response.text
    folder = folder_response.json()
    api_client.created_folders.append(folder["id"])
    assert folder["owner_id"] == owner.id

    upload_response = api_client.client.post(
        "/api/v1/files/upload",
        headers=owner.auth_headers,
        files={"file": ("private.txt", b"owner only", "text/plain")},
    )
    assert upload_response.status_code == 201, upload_response.text
    file_id = upload_response.json()["file"]["id"]
    api_client.created_files.append(file_id)

    file_url = f"/api/v1/files/{file_id}"
    folder_url = f"/api/v1/folders/{folder['id']}"
    share_response = api_client.client.post(
        f"{file_url}/share",
        headers=owner.auth_headers,
        json={"shared_with": viewer.id, "permission": "viewer", "shared_by": attacker.id},
    )
    assert share_response.status_code == 201, share_response.text
    assert share_response.json()["share"]["shared_by"] == owner.id

    attacker_requests = [
        ("GET", file_url, None),
        ("GET", f"{file_url}/download", None),
        ("GET", f"{file_url}/versions", None),
        ("PATCH", f"{file_url}/rename", {"name": "pwned.txt"}),
        ("PUT", f"{file_url}/move", {"folder_id": None}),
        ("POST", f"{file_url}/trash", None),
        ("POST", f"{file_url}/restore", None),
        (
            "POST",
            f"{file_url}/share",
            {"shared_with": attacker.id, "permission": "editor", "shared_by": owner.id},
        ),
        ("DELETE", f"{file_url}/share/{viewer.id}", None),
        ("DELETE", file_url, None),
        ("GET", folder_url, None),
        ("PUT", folder_url, {"name": "pwned"}),
        ("DELETE", folder_url, None),
        ("POST", "/api/v1/folders", {"name": "inside victim", "parent_id": folder["id"]}),
    ]
    for method, url, body in attacker_requests:
        response = api_client.client.request(method, url, headers=attacker.auth_headers, json=body)
        assert response.status_code == 404, f"{method} {url}: {response.status_code} {response.text}"

    attacker_upload = api_client.client.post(
        "/api/v1/files/upload",
        headers=attacker.auth_headers,
        files={"file": ("mine.txt", b"attacker file", "text/plain")},
    )
    assert attacker_upload.status_code == 201, attacker_upload.text
    attacker_file_id = attacker_upload.json()["file"]["id"]
    upload_into_victim = api_client.client.post(
        "/api/v1/files/upload",
        headers=attacker.auth_headers,
        data={"folder_id": folder["id"]},
        files={"file": ("mine.txt", b"attacker file", "text/plain")},
    )
    assert upload_into_victim.status_code == 404, upload_into_victim.text
    move_into_victim = api_client.client.put(
        f"/api/v1/files/{attacker_file_id}/move",
        headers=attacker.auth_headers,
        json={"folder_id": folder["id"]},
    )
    assert move_into_victim.status_code == 404, move_into_victim.text
    api_client.client.delete(f"/api/v1/files/{attacker_file_id}", headers=attacker.auth_headers)

    attacker_folder = api_client.client.post(
        "/api/v1/folders",
        headers=attacker.auth_headers,
        json={"name": f"Attacker {api_client.run_id}"},
    )
    assert attacker_folder.status_code == 201, attacker_folder.text
    attacker_folder_id = attacker_folder.json()["id"]
    reparent_into_victim = api_client.client.put(
        f"/api/v1/folders/{attacker_folder_id}",
        headers=attacker.auth_headers,
        json={"parent_id": folder["id"]},
    )
    assert reparent_into_victim.status_code == 404, reparent_into_victim.text
    api_client.client.delete(f"/api/v1/folders/{attacker_folder_id}", headers=attacker.auth_headers)

    shared_list = api_client.client.get("/api/v1/files/shared", headers=attacker.auth_headers)
    assert shared_list.status_code == 200, shared_list.text
    assert all(item["id"] != file_id for item in shared_list.json()["files"])

    spoofed_folder = api_client.client.post(
        "/api/v1/folders",
        headers=attacker.auth_headers,
        json={"name": f"Spoofed {api_client.run_id}", "owner_id": owner.id},
    )
    assert spoofed_folder.status_code == 201, spoofed_folder.text
    assert spoofed_folder.json()["owner_id"] == attacker.id
    api_client.client.delete(
        f"/api/v1/folders/{spoofed_folder.json()['id']}", headers=attacker.auth_headers
    )

    assert api_client.client.get(file_url, headers=viewer.auth_headers).status_code == 200
    viewer_download = api_client.client.get(f"{file_url}/download", headers=viewer.auth_headers)
    assert viewer_download.status_code == 200, viewer_download.text
    viewer_rename = api_client.client.patch(
        f"{file_url}/rename", headers=viewer.auth_headers, json={"name": "viewer.txt"}
    )
    assert viewer_rename.status_code == 403, viewer_rename.text
    viewer_delete = api_client.client.delete(file_url, headers=viewer.auth_headers)
    assert viewer_delete.status_code == 403, viewer_delete.text

    owner_get = api_client.client.get(file_url, headers=owner.auth_headers)
    assert owner_get.status_code == 200, owner_get.text
    assert owner_get.json()["name"] == "private.txt"
    assert owner_get.json()["is_trashed"] is False

    leave_share = api_client.client.delete(f"{file_url}/share/{viewer.id}", headers=viewer.auth_headers)
    assert leave_share.status_code == 204, leave_share.text
    assert api_client.client.get(file_url, headers=viewer.auth_headers).status_code == 404

    assert api_client.client.delete(file_url, headers=owner.auth_headers).status_code == 204
    api_client.created_files.remove(file_id)
    assert api_client.client.delete(folder_url, headers=owner.auth_headers).status_code == 204
    api_client.created_folders.remove(folder["id"])
