import pytest

from knowledge_base.documents.location import Audience, MisplacedFileError, locate


def test_a_team_folder_is_for_that_team_only() -> None:
    location = locate("knowledge/teams/search/hr/leave policy.md")
    assert location.audience == Audience.of_team("search")
    assert location.name == "leave policy.md"


def test_the_shared_folder_is_for_every_team() -> None:
    assert locate("knowledge/shared/handbook.txt").audience == Audience.everyone()


def test_a_team_called_shared_does_not_open_its_files_to_everyone() -> None:
    private = locate("knowledge/teams/shared/plan.md").audience
    assert private != Audience.everyone()
    assert private.tag != Audience.everyone().tag


def test_a_team_reads_its_own_files_and_the_shared_ones() -> None:
    assert Audience.readable_by("search") == (Audience.of_team("search"), Audience.everyone())


@pytest.mark.parametrize(
    "key",
    [
        "handbook.md",
        "knowledge/handbook.md",
        "knowledge/teams/handbook.md",
        "knowledge/teams/search/",
        "knowledge/teams/Search/a.md",
        "knowledge/teams/ab/a.md",
        "knowledge/teams//a.md",
        "knowledge/teams/search/../ads/a.md",
        "knowledge/shared/./a.md",
        "knowledge/shared//a.md",
        "knowledge/other/a.md",
        "Knowledge/shared/a.md",
        "",
    ],
)
def test_a_file_anywhere_else_belongs_to_nobody(key: str) -> None:
    with pytest.raises(MisplacedFileError):
        locate(key)
