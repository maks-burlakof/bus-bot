# Release a version

The task: understand what CI runs and publish a new version with the manual
Release workflow.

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

Superseded pull-request runs are cancelled. Dependabot groups uv updates into
one `chore:` pull request labelled `dependencies`; `CODEOWNERS` requests review
from `@maks-burlakof`. Pull requests merge with rebase, never merge commits.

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

The `release` environment can require reviewers in repository settings. `main`
is protected: pull requests are required, and force pushes and deletions are
blocked.

## Check

The release page exists, the tag points at the merged release commit, and the
container package has both `vX.Y` and `latest` tags. For deployment steps see
[Deploy and upgrade](deploy-and-upgrade.md).
