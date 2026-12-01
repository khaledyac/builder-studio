"""`task dev` loads the seed data in `dev/seed/firestore/` into the Firestore emulator."""

import json
from pathlib import Path
from typing import Any

from google.cloud import firestore

from studio.contracts.registry import RegistryRecord

SEED = Path(__file__).resolve().parents[2] / "dev" / "seed" / "firestore"
DRAFT_APP = "shelf-gaps"


def seed_documents() -> dict[str, dict[str, Any]]:
    """Every document in the seed files, by its path in Firestore."""
    return {
        f"{file.relative_to(SEED).with_suffix('').as_posix()}/{document_id}": document
        for file in SEED.rglob("*.json")
        for document_id, document in json.loads(file.read_text()).items()
    }


def test_the_draft_app_reads_back_as_a_valid_registry_record(
    firestore_client: firestore.Client,
) -> None:
    snapshot = firestore_client.collection("registry").document(DRAFT_APP).get()

    record = RegistryRecord.model_validate(snapshot.to_dict())

    assert record.status == "draft"


def test_every_seed_document_reads_back_as_in_its_file(firestore_client: firestore.Client) -> None:
    seed = seed_documents()

    loaded = {path: firestore_client.document(path).get().to_dict() for path in seed}

    assert loaded == seed
