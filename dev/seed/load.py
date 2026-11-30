"""Loads the seed data into the Firestore emulator. `task dev` runs it once the stack is healthy.

Each JSON file under `firestore/` is a collection, named by its path, that maps document IDs to
documents: `firestore/registry.json` holds the `registry` collection, and
`firestore/synthetic-data/retail/stores-readonly.json` the `stores-readonly` subcollection of the
`synthetic-data/retail` document.

It uses the standard library only, so it runs in a stock Python image, with nothing to build.
`tests/test_seed_files.py` checks the files against the contracts.
"""

import http.client
import json
import os
from pathlib import Path

FIRESTORE = Path(__file__).parent / "firestore"

type Json = bool | int | float | str | list[Json] | dict[str, Json] | None
type Document = dict[str, Json]


def documents() -> dict[str, Document]:
    """Every seed document, by its path in Firestore."""
    seed: dict[str, Document] = {}
    for file in sorted(FIRESTORE.rglob("*.json")):
        collection = file.relative_to(FIRESTORE).with_suffix("").as_posix()
        for document_id, document in json.loads(file.read_text()).items():
            seed[f"{collection}/{document_id}"] = document
    return seed


def firestore_value(value: Json) -> Json:
    """A JSON value, typed the way the Firestore REST API expects."""
    match value:
        case bool():
            return {"booleanValue": value}
        case int():
            return {"integerValue": str(value)}
        case float():
            return {"doubleValue": value}
        case str():
            return {"stringValue": value}
        case list():
            return {"arrayValue": {"values": [firestore_value(item) for item in value]}}
        case dict():
            return {"mapValue": {"fields": fields(value)}}
        case None:
            return {"nullValue": None}


def fields(document: Document) -> Json:
    return {name: firestore_value(value) for name, value in document.items()}


def commit(host: str, database: str, seed: dict[str, Document]) -> None:
    """Writes every document in one commit, replacing any document already at its path."""
    writes: list[Json] = [
        {"update": {"name": f"{database}/documents/{path}", "fields": fields(document)}}
        for path, document in seed.items()
    ]
    connection = http.client.HTTPConnection(host, timeout=30)
    connection.request(
        "POST",
        f"/v1/{database}/documents:commit",
        json.dumps({"writes": writes}),
        {"Content-Type": "application/json"},
    )
    response = connection.getresponse()
    if response.status != http.HTTPStatus.OK:
        raise SystemExit(f"Firestore refused the seed data: {response.status} {response.read()!r}")


def main() -> None:
    project = os.environ["GOOGLE_CLOUD_PROJECT"]
    seed = documents()
    commit(os.environ["FIRESTORE_EMULATOR_HOST"], f"projects/{project}/databases/(default)", seed)
    print(f"Loaded {len(seed)} seed documents into Firestore, in project {project}.")


if __name__ == "__main__":
    main()
