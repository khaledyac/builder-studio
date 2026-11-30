# 0008 · Pub/Sub emulator in the local stack

- **Status:** accepted
- **Date:** 2026-11-30
- **Step:** 03

## Context

The local stack (`task dev`) lets engineers, code assistants and CI run everything without cloud access, and the hub sends GitHub, deploy and review events through Pub/Sub. Google ships a Pub/Sub emulator, but the only documented way to start it is `gcloud beta emulators pubsub start`. There's no GA command: the GA `gcloud emulators` group only has Firestore and Spanner. `AGENTS.md` rules out `gcloud beta`, and preview or beta features.

That rule keeps pre-GA services, with no SLA and liable to change without notice, out of what we build and run on Google Cloud. An emulator isn't a Google Cloud service: it's a local program, it never sees real data, and nothing deployed depends on it.

## Decision

We use Google's official Pub/Sub emulator, and start it with its own launcher, never through `gcloud beta`. This is option A, decided with the repo owner.

- **Image:** it runs from Google's emulators image, `gcr.io/google.com/cloudsdktool/google-cloud-cli:<version>-emulators`, pinned by version and digest in `dev/compose.yaml`.
- **Launcher:** `/google-cloud-sdk/platform/pubsub-emulator/bin/cloud-pubsub-emulator`, the program that `gcloud beta emulators pubsub start` runs.
- **Laptops and CI only:** it's part of `dev/compose.yaml`, nothing else. No cloud environment, Terraform module or pipeline runs it.
- **Same code as production:** code reaches it through `PUBSUB_EMULATOR_HOST`, which Google's client libraries read.

The Firestore emulator comes from the same image, through the GA `gcloud emulators firestore start`.

Options we didn't take:

- **`gcloud beta emulators pubsub start`:** the same emulator, but it breaks the letter of the rule, and puts a `gcloud beta` command in the repo for others to copy.
- **A third-party emulator:** not Google's, so it can drift further from the real service, and it adds a supplier.
- **A real topic in a dev project:** it needs cloud access and credentials on every laptop and in CI, it costs money, and parallel stacks would share it.
- **No Pub/Sub locally, with a fake behind an interface:** Google's client libraries would go untested until the code reaches the cloud.

## Consequences

- Tests use the same client libraries and code paths as production, with no credentials and no cloud access.
- The emulator is a fake: Google says its implementation may be incomplete or differ from the real system. Anything that relies on the real service's guarantees, such as ordering, retries or dead-lettering, still needs checking in a cloud environment.
- The launcher's path is a detail of the SDK's layout, not a documented interface. When the image is bumped, the CI job shows whether it moved.
- Revisit when Google ships a GA `gcloud emulators pubsub start`, and switch to it.
