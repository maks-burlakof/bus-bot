# Automated production deployment from GitHub Releases

Bus Bot production runs on a shared Debian VPS with Docker, next to other projects. The manual Release workflow already publishes tagged GitHub Releases and GHCR images (`vX.Y`, `latest`). We decided that a successful Release dispatches a separate Deploy workflow on the release tag; the workflow renders runtime configuration from GitHub Repository Secrets and Variables, pulls the immutable `vX.Y` image on the host over SSH, replaces the Compose service, verifies Docker health plus startup log events and a stability window, and removes previous bus-bot images after success. Each rollout is recorded through the GitHub Deployments API in the `production` environment. A failed rollout restores the previous image, Compose file, and `.env` and is marked as a failed deployment; no database backup or restore is performed, and rollback may fail when data changed incompatibly.

## Considered Options

- Build on the host from a repository checkout: rejected; the host stays self-contained and receives only the release image, Compose file, deploy script, and rendered `.env`.
- Trigger deployment from the `release` event: rejected; releases created with `GITHUB_TOKEN` do not emit `release` events, so the Release workflow dispatches the Deploy workflow explicitly on the tag.
- Job-level `environment: production` for deployment tracking: rejected because a manual deploy from `main` would record the `main` commit; the Deployments API records the release tag explicitly.
- Pre-deploy database backups or a migration compatibility rule: rejected; the owner prefers fixing forward with a new release and accepts that rollback can fail on incompatible data.
- Keeping previous images on the host: rejected; old images are removed after a successful release, while older releases remain in GHCR for manual rollback.

## Consequences

- Public workflow logs must never contain secrets or raw bot logs; deployment diagnostics stay on the host with mode 600.
- A manual Deploy run without a tag deploys the latest published release, which is the retry path after a failed rollout; an explicit tag can redeploy or roll back to an older release whose image is still in GHCR.
- Docker cleanup is scoped to the bus-bot repository because the VPS hosts other projects; `docker system prune` and volume removal are never used.
