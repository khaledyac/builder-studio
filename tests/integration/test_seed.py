"""`task dev` loads the seed data in `dev/seed/firestore/` into the Firestore emulator."""

from google.cloud import firestore

from studio.contracts.registry import RegistryRecord

DRAFT_APP = "shelf-gaps"


def test_the_draft_app_reads_back_as_a_valid_registry_record(
    firestore_client: firestore.Client,
) -> None:
    snapshot = firestore_client.collection("registry").document(DRAFT_APP).get()

    record = RegistryRecord.model_validate(snapshot.to_dict())

    assert record.status == "draft"
