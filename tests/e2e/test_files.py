"""What admins see of the files, and can do about them."""

import json
from uuid import uuid4

import psycopg
import pytest
from conftest import System
from fake_services import PEOPLE
from qdrant_client import models

from knowledge_base.bootstrap import run_check_all


def test_an_admin_sees_every_file_and_why_one_is_refused(system: System) -> None:
    good, bad = "knowledge/shared/admin-a.md", "knowledge/shared/admin-b.md"
    system.put(good, "The lobby closes at nine.")
    system.put(bad, "| Name | Salary |\n|---|---|\n| Ali | 414141 |", expect="refused")
    first = system.admin("GET", "/files?after=knowledge/shared/admin-&limit=1").json()
    assert [(file["key"], file["status"], file["reason"], file["passages"]) for file in first["files"]] == [
        (good, "ready", None, 1)
    ]
    second = system.admin("GET", f"/files?after={first['next_after']}&limit=1").json()["files"]
    assert [(file["key"], file["reason"]) for file in second] == [(bad, "holds sensitive data: pay")]
    refused = system.admin("GET", "/files?status=refused&limit=200").json()
    assert bad in [file["key"] for file in refused["files"]]
    assert {file["status"] for file in refused["files"]} == {"refused"}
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


def test_everyone_signed_in_sees_the_files_but_only_an_admin_has_one_checked(system: System) -> None:
    key = "knowledge/shared/roles.md"
    system.put(key, "The roles are on the wall.")
    after = "/files?after=knowledge/shared/roles&limit=1"
    file_id = system.admin("GET", after).json()["files"][0]["id"]
    check = f"/files/{file_id}/check-again"
    for role in ("member", "approver"):
        assert system.browse("GET", after, f"session-of-{role}").json()["files"][0]["key"] == key
        refused = system.browse("POST", check, f"session-of-{role}")
        assert (refused.status_code, refused.json()["error"]["code"]) == (403, "forbidden")
    assert system.browse("POST", check, "session-of-admin", site="cross-site").status_code == 403
    assert system.browse("POST", check, "session-of-admin").status_code == 202

    lines = [json.loads(line) for line in system.logs.getvalue().splitlines()]
    assert [line["by"] for line in lines if line.get("document_id") == file_id] == [PEOPLE["session-of-admin"]["id"]]
    assert PEOPLE["session-of-admin"]["email"] not in system.logs.getvalue()


def test_a_session_that_is_over_or_cannot_be_checked_opens_nothing(system: System) -> None:
    for session, status, code in (("ended", 401, "unauthorized"), ("session-of-an-outage", 503, "not_ready")):
        response = system.browse("GET", "/files", session)
        assert (response.status_code, response.json()["error"]["code"]) == (status, code)


def test_checking_all_files_restores_everything_from_the_bucket(system: System) -> None:
    kept, unrecorded, vanished = (f"knowledge/shared/{name}.txt" for name in ("kept", "unrecorded", "vanished"))
    system.put(kept, "The sauna is on the ninth floor.")
    system.put(unrecorded, "The trampoline is on the roof.")
    # Every passage is lost, one file's record too, and a file is gone from the bucket without a word.
    system.qdrant.delete(system.config.qdrant.collection, models.Filter(), wait=True)
    with psycopg.connect(system.dsn) as connection:
        connection.execute("DELETE FROM documents WHERE object_key = %s", (unrecorded,))
        connection.execute(
            "INSERT INTO documents (id, object_key, status, etag) VALUES (%s, %s, 'ready', 'old')", (uuid4(), vanished)
        )
    assert not system.ask("Where is the sauna?").json()["found"]

    run_check_all(system.config)

    system.eventually(lambda: "ninth floor" in system.ask("Where is the sauna?").text, "kept found")
    system.eventually(lambda: "roof" in system.ask("Where is the trampoline?").text, "unrecorded found")
    system.eventually(lambda: system.record(vanished)[0] == "deleted", "vanished deleted")
