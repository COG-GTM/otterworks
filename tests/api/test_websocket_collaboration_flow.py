import os
import time

import pytest
import socketio


pytestmark = [pytest.mark.api_flow, pytest.mark.websocket]


def _collab_url(base_url: str) -> str:
    return os.getenv("OTTERWORKS_COLLAB_WS_URL", base_url.replace("http://", "ws://").replace("https://", "wss://"))


def test_socketio_rejects_missing_or_invalid_token(base_url):
    sio = socketio.Client(reconnection=False, request_timeout=3)
    with pytest.raises(socketio.exceptions.ConnectionError):
        sio.connect(_collab_url(base_url), transports=["websocket"])

    invalid = socketio.Client(reconnection=False, request_timeout=3)
    with pytest.raises(socketio.exceptions.ConnectionError):
        invalid.connect(
            _collab_url(base_url),
            auth={"token": "not-a-valid-token"},
            transports=["websocket"],
        )


def test_socketio_two_sessions_join_same_document_and_presence_updates(api_client, base_url):
    owner = api_client.register_user("ws-owner")
    document = api_client.create_document(
        owner,
        title=f"WebSocket Document {api_client.run_id}",
        content="collaboration body",
    )
    document_id = document["id"]
    received_by_second: list[dict] = []

    client_a = socketio.Client(reconnection=False, request_timeout=5)
    client_b = socketio.Client(reconnection=False, request_timeout=5)

    @client_b.on("document-update")
    def on_document_update(data):
        received_by_second.append(data)

    try:
        client_a.connect(_collab_url(base_url), auth={"token": owner.access_token}, transports=["websocket"])
        client_b.connect(_collab_url(base_url), auth={"token": owner.access_token}, transports=["websocket"])

        assert client_a.call("join-document", {"documentId": document_id}, timeout=10) == {"success": True}
        assert client_b.call("join-document", {"documentId": document_id}, timeout=10) == {"success": True}

        presence_response = api_client.client.get(
            f"/api/v1/collab/documents/{document_id}/presence",
            headers=owner.auth_headers,
        )
        assert presence_response.status_code == 200, presence_response.text

        client_a.emit(
            "document-update",
            {"documentId": document_id, "update": {"text": f"hello {api_client.run_id}"}},
        )

        api_client.poll_until(
            lambda: received_by_second,
            lambda updates: len(updates) >= 1,
            timeout_seconds=10,
            interval_seconds=0.25,
            description="collaboration update fanout to second socket client",
        )
    finally:
        if client_a.connected:
            client_a.disconnect()
        if client_b.connected:
            client_b.disconnect()


def test_socketio_refuses_document_the_user_does_not_own(api_client, base_url):
    owner = api_client.register_user("ws-owner")
    intruder = api_client.register_user("ws-intruder")
    document = api_client.create_document(
        owner,
        title=f"WebSocket Private Document {api_client.run_id}",
        content="private body",
    )
    document_id = document["id"]
    synced: list[dict] = []
    history: list[dict] = []
    received_by_owner: list[dict] = []

    owner_client = socketio.Client(reconnection=False, request_timeout=5)
    intruder_client = socketio.Client(reconnection=False, request_timeout=5)

    @owner_client.on("document-update")
    def on_owner_update(data):
        received_by_owner.append(data)

    @intruder_client.on("sync-document")
    def on_sync(data):
        synced.append(data)

    @intruder_client.on("document-history")
    def on_history(data):
        history.append(data)

    try:
        owner_client.connect(_collab_url(base_url), auth={"token": owner.access_token}, transports=["websocket"])
        intruder_client.connect(
            _collab_url(base_url), auth={"token": intruder.access_token}, transports=["websocket"]
        )
        assert owner_client.call("join-document", {"documentId": document_id}, timeout=10) == {"success": True}

        ack = intruder_client.call("join-document", {"documentId": document_id}, timeout=10)
        assert ack["success"] is False

        intruder_client.emit("document-update", {"documentId": document_id, "update": {"text": "pwned"}})
        intruder_client.emit("request-history", {"documentId": document_id, "limit": 50})
        time.sleep(1)

        assert synced == []
        assert history == []
        assert received_by_owner == []
    finally:
        if owner_client.connected:
            owner_client.disconnect()
        if intruder_client.connected:
            intruder_client.disconnect()
