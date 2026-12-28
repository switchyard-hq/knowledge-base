"""Who may read a file, decided only by the folder it was put in.

knowledge/teams/<team-slug>/... is for that team, knowledge/shared/... for
every team. Anything else belongs to nobody and is refused.
"""

import re
from dataclasses import dataclass
from typing import Self

ROOT_FOLDER = "knowledge"
TEAMS_FOLDER = "teams"
SHARED_FOLDER = "shared"

# team-manager's rule for a team's slug.
_TEAM_SLUG = re.compile(r"[a-z][a-z0-9-]{2,39}")


class MisplacedFileError(Exception):
    """The file is not in a team's folder or the shared one."""


@dataclass(frozen=True, slots=True)
class Audience:
    """Who may read a file: one team, or everyone when team is None."""

    team: str | None

    @classmethod
    def of_team(cls, slug: str) -> Self:
        """Return the audience of a team's own files."""
        return cls(slug)

    @classmethod
    def everyone(cls) -> Self:
        """Return the audience of shared files."""
        return cls(None)

    @classmethod
    def readable_by(cls, slug: str) -> tuple[Self, Self]:
        """Return every audience whose files the team may read."""
        return cls.of_team(slug), cls.everyone()

    @property
    def tag(self) -> str:
        """The audience as stored with each passage; a team called "shared" stays apart."""
        return "shared" if self.team is None else f"team:{self.team}"


@dataclass(frozen=True, slots=True)
class Location:
    """Where a file is: its S3 key, its own name and who may read it."""

    key: str
    name: str
    audience: Audience


def locate(key: str) -> Location:
    """Return the location an S3 key names, or raise MisplacedFileError."""
    folders = key.split("/")
    if any(part in {"", ".", ".."} for part in folders):
        raise MisplacedFileError
    match folders:
        case [root, shared, *_, name] if (root, shared) == (ROOT_FOLDER, SHARED_FOLDER):
            return Location(key, name, Audience.everyone())
        case [root, teams, slug, *_, name] if (root, teams) == (ROOT_FOLDER, TEAMS_FOLDER):
            if _TEAM_SLUG.fullmatch(slug):
                return Location(key, name, Audience.of_team(slug))
    raise MisplacedFileError
