"""The seed data that `task dev` loads, checked against the contracts in `task test`, no Docker.

Each JSON file under `dev/seed/firestore/` is a Firestore collection, named by its path, that maps
document IDs to documents.
"""

import json
from pathlib import Path
from typing import Annotated, Any

import pytest
from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from studio.contracts.common import SLUG, DomainId, UserId
from studio.contracts.registry import RegistryRecord

FIRESTORE = Path(__file__).parents[1] / "firestore"


class SeedDocument(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class User(SeedDocument):
    """A person, as Okta knows them. The local IAP stand-in signs their tokens with these claims."""

    user_id: UserId
    handle: Annotated[str, StringConstraints(pattern=SLUG, max_length=20)]
    """What a developer picks to sign in as this user locally."""
    name: str
    email: str
    groups: Annotated[list[str], Field(min_length=1)]
    """Their Okta groups."""


class Domain(SeedDocument):
    domain: DomainId
    name: str
    owner: UserId
    """The Domain Owner."""


COLLECTIONS: dict[str, tuple[type[BaseModel], str]] = {
    "users": (User, "user_id"),
    "domains": (Domain, "domain"),
    "registry": (RegistryRecord, "app_id"),
}
"""Each seed collection's model, and the field that holds a document's own ID."""


def raw(collection: str) -> dict[str, Any]:
    """The documents in one seed collection, by document ID, as the file holds them."""
    return json.loads((FIRESTORE / f"{collection}.json").read_text())


def read[T: BaseModel](collection: str, model: type[T]) -> dict[str, T]:
    return {key: model.model_validate(document) for key, document in raw(collection).items()}


@pytest.mark.parametrize(
    ("collection", "model", "id_field"),
    [(collection, model, id_field) for collection, (model, id_field) in COLLECTIONS.items()],
    ids=list(COLLECTIONS),
)
def test_each_document_is_valid_and_stored_under_its_own_id(
    collection: str, model: type[BaseModel], id_field: str
) -> None:
    documents = raw(collection)

    # Dumping a valid document gives the file's content back, unless a field is unknown or loose.
    valid = [
        model.model_validate(document).model_dump(mode="json") for document in documents.values()
    ]

    assert {document[id_field]: document for document in valid} == documents


def test_a_developer_can_sign_in_as_the_builder_or_the_domain_owner() -> None:
    handles = [user.handle for user in read("users", User).values()]

    assert sorted(handles) == ["builder", "domain-owner"]


def test_the_draft_app_belongs_to_the_builder_in_the_retail_domain() -> None:
    users = read("users", User)
    registry = read("registry", RegistryRecord).values()

    [draft] = [record for record in registry if record.status == "draft"]

    assert (users[draft.owner].handle, draft.domain) == ("builder", "retail")


def test_the_retail_domain_belongs_to_the_domain_owner() -> None:
    users = read("users", User)

    retail = read("domains", Domain)["retail"]

    assert users[retail.owner].handle == "domain-owner"
