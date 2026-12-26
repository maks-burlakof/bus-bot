# Release a version

The task: understand what CI runs and publish a new version with the manual
Release workflow, which then triggers the production deployment.

## Continuous integration

`.github/workflows/ci.yml` runs five jobs on pull requests, pushes to `main`,
and manual dispatches:

- `lint` — `pre-commit run --all-files` (ruff, format, file hooks, mypy, docs
  check);
- `typecheck` — `mypy src` in strict mode;
- `test` — pytest with coverage artifacts; coverage fails below 85%;
- `docs` — documentation checks and `mkdocs build --strict`;
- `build` — builds the Docker image; on `main` it pushes
  `ghcr.io/maks-burlakof/bus-bot:sha-<full-sha>` and `:main`.

Superseded pull-request runs are cancelled. Dependabot groups uv, Docker, and
GitHub Actions updates into weekly `chore:` pull requests labelled
`dependencies`;
GitHub Actions references are pinned to commit SHAs. `CODEOWNERS` requests
review from `@maks-burlakof`. Pull requests merge with rebase, never merge
commits.

See [Run tests and type checks](run-tests-and-checks.md) for the local commands
behind the jobs.

## Release workflow

The `Release` workflow is manual and runs only from `main`:

1. In GitHub Actions, run **Release** on the `main` branch (or run
   `gh workflow run release.yml --ref main`).
2. The workflow verifies that the latest CI run for the commit succeeded.
3. It finds the highest `vMAJOR.MINOR` tag and increments the minor part
   (`v3.0 → v3.1`); with no matching tag it starts at `v0.1`. An existing tag is
   never reused.
4. It bumps `pyproject.toml` and `uv.lock`, opens a release pull request, waits
   for its checks, and merges it with rebase.
5. It verifies CI on the merged commit, creates the annotated tag, creates a
   GitHub Release with generated notes, deletes the release branch, and retags
   the already-built CI image as `vX.Y` and `latest` using
   `docker buildx imagetools create`. The image is not rebuilt.
6. It dispatches the `Deploy` workflow on the new release tag. The Release
   workflow succeeds when the dispatch is accepted; the deployment runs as a
   separate workflow run and is recorded as a GitHub Deployment in the
   `production` environment. A failed deployment does not unpublish the release:
   it is marked as a failed deployment, the administrator receives a Telegram
   notification, and the deployment can be retried manually with the latest
   release.

The `release` environment can require reviewers in repository settings. `main`
is protected: pull requests are required, and force pushes and deletions are
blocked.

Releases created with `GITHUB_TOKEN` do not emit `release` events, so the
Release workflow dispatches `deploy.yml` explicitly on the release tag instead
of relying on a `release: published` trigger. The Deploy workflow also has a
manual `workflow_dispatch` trigger whose `tag` input is optional; an empty input
resolves the latest published release.

## Check

The release page exists, the tag points at the merged release commit, and the
container package has both `vX.Y` and `latest` tags. The `production`
deployment finishes with state `success` and the administrator receives the
Telegram notification. If the deployment fails, the deployment state is
`failure` and the automatic rollback result is reported in the workflow summary
and notification; see [Deploy and upgrade](deploy-and-upgrade.md#rollback).
