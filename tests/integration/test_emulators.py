"""The emulators answer Google's own client libraries, as the real services do."""

import uuid

from google.cloud import firestore, pubsub_v1


def test_firestore_reads_back_the_document_it_was_given(firestore_client: firestore.Client) -> None:
    document = firestore_client.collection("examples").document(uuid.uuid4().hex)

    document.set({"name": "Example app", "builds": 3})

    assert document.get().to_dict() == {"name": "Example app", "builds": 3}


def test_pubsub_delivers_a_published_message_to_a_pull_subscription(
    publisher: pubsub_v1.PublisherClient, subscriber: pubsub_v1.SubscriberClient, project_id: str
) -> None:
    topic = publisher.topic_path(project_id, f"examples-{uuid.uuid4().hex}")
    subscription = subscriber.subscription_path(project_id, f"examples-{uuid.uuid4().hex}")
    publisher.create_topic(name=topic)
    subscriber.create_subscription(name=subscription, topic=topic)

    publisher.publish(topic, b"session started").result(timeout=10)

    response = subscriber.pull(subscription=subscription, max_messages=1, timeout=10)
    assert [received.message.data for received in response.received_messages] == [
        b"session started"
    ]
