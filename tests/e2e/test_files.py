"""What admins see of the files, and can do about them."""

from uuid import uuid4

import pytest
from conftest import System
from qdrant_client import models


def test_an_admin_sees_every_file_and_why_one_is_refused(system: System) -> None:
    good, bad = "knowledge/shared/admin-a.md", "knowledge/shared/admin-b.md"
    system.put(good, "The lobby closes at nine.")
    system.put(bad, "| Name | Salary |\n|---|---|\n| Ali | 414141 |", expect="refused")
    first = system.admin("GET", "/files?after=knowledge/shared/admin-&limit=1").json()
    assert [(f["key"], f["status"], f["reason"], f["passages"]) for f in first["files"]] == [(good, "ready", None, 1)]
    second = system.admin("GET", f"/files?after={first['next_after']}&limit=1").json()["files"]
    assert [(f["key"], f["reason"]) for f in second] == [(bad, "holds sensitive data: pay")]
    refused = system.admin("GET", "/files?status=refused&limit=200").json()
    assert bad in [f["key"] for f in refused["files"]]
    assert {f["status"] for f in refused["files"]} == {"refused"}
    assert refused["next_after"] is None


def test_checking_a_file_again_restores_lost_passages(system: System) -> None:
    key, question = "knowledge/shared/bicycles (new).txt", "Where do bicycles go?"
    system.put(key, "Bicycles go in the shed behind the garden.")
    file_id = system.admin("GET", "/files?after=knowledge/shared/bicycles&limit=1").json()["files"][0]["id"]
    this_file = models.FieldCondition(key="document_id", match=models.MatchValue(value=file_id))
    system.qdrant.delete(system.config.qdrant.collection, models.Filter(must=[this_file]), wait=True)
    assert not system.ask(question).json()["found"]
    assert system.admin("POST", f"/files/{file_id}/check-again").status_code == 202
    system.eventually(lambda: system.ask(question).json()["found"], "found again")
    assert system.record(key)[0] == "ready"


@pytest.mark.parametrize(
    ("path", "status", "code"),
    [
        (f"/files/{uuid4()}/check-again", 404, "not_found"),
        ("/files/zanzibar/check-again", 400, "invalid_request"),
    ],
)
def test_an_unknown_file_cannot_be_checked(system: System, path: str, status: int, code: str) -> None:
    response = system.admin("POST", path)
    assert (response.status_code, response.json()["error"]["code"]) == (status, code)


@pytest.mark.parametrize("token", ["wrong", "é"])
def test_files_are_for_admins_only(system: System, token: str) -> None:
    for method, path in (("GET", "/files"), ("POST", f"/files/{uuid4()}/check-again")):
        response = system.http.request(
            method, f"/admin/v1/knowledge{path}", headers={b"Authorization": f"Bearer {token}".encode()}
        )
        assert (response.status_code, response.json()["error"]["code"]) == (401, "unauthorized")
    assert system.http.get("/admin/v1/knowledge/files").status_code == 401
