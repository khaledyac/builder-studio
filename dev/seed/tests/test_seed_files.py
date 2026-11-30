"""The seed data that `task dev` loads, checked against the contracts in `task test`, no Docker.

Each JSON file under `dev/seed/firestore/` is a Firestore collection, named by its path, that maps
document IDs to documents.
"""

import json
from pathlib import Path
from typing import Any

from studio.contracts.registry import RegistryRecord

FIRESTORE = Path(__file__).parents[1] / "firestore"


def read(collection: str) -> dict[str, Any]:
    """The documents in one seed collection, by document ID."""
    return json.loads((FIRESTORE / f"{collection}.json").read_text())


def test_the_draft_app_is_a_valid_registry_record() -> None:
    [draft] = [RegistryRecord.model_validate(record) for record in read("registry").values()]

    assert draft.status == "draft"
