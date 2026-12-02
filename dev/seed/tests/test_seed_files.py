"""The seed data that `task dev` loads, checked against the contracts in `task test`, no Docker.

Each JSON file under `dev/seed/firestore/` is a Firestore collection, named by its path, that maps
document IDs to documents.
"""

import json
import re
from datetime import date
from pathlib import Path
from typing import Annotated, Any, Literal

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


class Store(SeedDocument):
    """A row of the synthetic data behind the retail domain's `stores-readonly` connector."""

    store_id: str
    name: str
    region: str
    format: Literal["hypermarket", "supermarket", "convenience"]
    opened_on: date


class Product(SeedDocument):
    """A row of the synthetic data behind the retail domain's `products-readonly` connector."""

    sku: str
    name: str
    category: str
    unit_price_cents: Annotated[int, Field(gt=0)]
    currency: Literal["EUR"]


COLLECTIONS: dict[str, tuple[type[BaseModel], str]] = {
    "users": (User, "user_id"),
    "domains": (Domain, "domain"),
    "registry": (RegistryRecord, "app_id"),
    "synthetic-data/retail/stores-readonly": (Store, "store_id"),
    "synthetic-data/retail/products-readonly": (Product, "sku"),
}
"""Each seed collection's model, and the field that holds a document's own ID."""

EMAIL = re.compile(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)")
OKTA_USER_ID = re.compile(r"\b00u\w+")
MADE_UP_USER_ID = re.compile(r"00useed[a-z0-9]{13}")
"""An Okta user ID is `00u` and 17 more characters. The seed's start with `00useed`."""


def raw(collection: str) -> dict[str, Any]:
    """The documents in one seed collection, by document ID, as the file holds them."""
    return json.loads((FIRESTORE / f"{collection}.json").read_text())


def read[T: BaseModel](collection: str, model: type[T]) -> dict[str, T]:
    return {key: model.model_validate(document) for key, document in raw(collection).items()}


def seed_files() -> list[Path]:
    return sorted(FIRESTORE.rglob("*.json"))


def test_every_seed_file_is_checked_against_a_model() -> None:
    collections = [file.relative_to(FIRESTORE).with_suffix("").as_posix() for file in seed_files()]

    assert sorted(collections) == sorted(COLLECTIONS)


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


def test_every_email_address_is_at_the_domain_reserved_for_examples() -> None:
    text = "".join(file.read_text() for file in seed_files())

    assert {address.group(1) for address in EMAIL.finditer(text)} == {"example.com"}


def test_every_okta_user_id_is_made_up() -> None:
    text = "".join(file.read_text() for file in seed_files())

    user_ids = set(OKTA_USER_ID.findall(text))

    assert user_ids
    assert [user_id for user_id in user_ids if not MADE_UP_USER_ID.fullmatch(user_id)] == []
