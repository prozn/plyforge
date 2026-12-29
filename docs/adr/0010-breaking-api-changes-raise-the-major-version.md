# Breaking API changes raise Plyforge's major version, not the API's path

The API stays at `/api/v1` when a release breaks it, and Plyforge's major version is the only signal. 2.0 is the first such release: it replaces the worker pages' `current_test`, and the tests their Blocks and Batches name, with work of either kind, a Test or a Datagen run. One instance serves one version of its API, to its own web app and a small team's scripts, and `compose.yml` never moves to a new major version by itself.

## Considered Options

- **Move to `/api/v2`**: an old script fails with a clear 404. But every script would have to change its address, even those that never read what changed, for a break in the worker data alone.
- **Serve both paths for a while**: nothing breaks at once, but each change is then made and tested twice, for a handful of scripts.
- **Only ever add fields**: we did this until 1.2. Describing two kinds of work that way leaves two parallel sets of fields in every worker view.

## Consequences

- A script that reads a replaced field finds it missing rather than being refused, so the release notes of a major version list every field and address that changed.
- Webhook payloads carry the same models, so they change with the same major version.
