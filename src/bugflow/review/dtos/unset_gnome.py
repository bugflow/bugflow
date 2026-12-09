"""The request and response of ``UnsetGnomeUseCase``."""

from pydantic import BaseModel, ConfigDict

from bugflow.review.domain.models.gnome_setting import (
    DEFAULT_TENANT,
    Behaviour,
)


class UnsetGnomeRequest(BaseModel):
    """An operator's instruction: this repository is to hold no setting
    of this gnome."""

    model_config = ConfigDict(frozen=True)

    forge: str
    repo: str
    gnome: str
    #: Whose gnome it is (ADR 012).
    tenant: str = DEFAULT_TENANT
    #: Who asked: an identity at the identity provider, or the program.
    set_by: str


class UnsetGnomeResponse(BaseModel):
    model_config = ConfigDict(frozen=True)

    forge: str
    repo: str
    gnome: str
    tenant: str = DEFAULT_TENANT
    #: False if the repository held no setting of the gnome, and nothing
    #: was recorded.
    changed: bool
    #: What it was before, or None where it had no setting.
    was_behaviour: Behaviour | None = None
    was_profile: str | None = None
