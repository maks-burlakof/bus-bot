# Deploy and upgrade

The task: deploy Bus Bot to production on a VPS with GitHub Actions, let a new
release roll out automatically, and recover when a rollout fails.

Production runs on a Debian VPS with Docker Compose, next to other projects. A
dedicated deploy user owns one directory (default `~/bus-bot`, configurable with
`DEPLOY_PATH`) and the host has no repository checkout. The container image is
pulled anonymously from GHCR by release tag `vX.Y`; runtime configuration is
rendered from GitHub Repository Secrets and Variables on every deploy. Each
rollout is recorded as a GitHub Deployment in the `production` environment. For
the release side see [Release a version](release-a-version.md#release-workflow).

## First deployment

### Prepare the host

Create a Debian user for deployments, add it to the `docker` group, and add a
dedicated SSH public key for GitHub Actions:

```bash
sudo adduser --disabled-password --gecos "" deploy
sudo usermod -aG docker deploy
```

Log in as the new user (or reconnect) so the `docker` group applies, then add
the public key to `~/.ssh/authorized_keys`:

```bash
sudo -iu deploy
mkdir -p ~/.ssh
chmod 700 ~/.ssh
printf '%s\n' '<public-key>' >> ~/.ssh/authorized_keys
chmod 600 ~/.ssh/authorized_keys
```

Generate a dedicated key pair locally; the private key goes to GitHub and the
public key to the host:

```bash
ssh-keygen -t ed25519 -C github-actions-bus-bot -f ~/.ssh/bus_bot_deploy
ssh -i ~/.ssh/bus_bot_deploy deploy@<host> docker version
```

Pin the host key instead of trusting it on first use. Run `ssh-keyscan -t ed25519
<host>` (add `-p <port>` for a non-standard SSH port), verify the fingerprint
through the VPS provider console, and store the resulting `known_hosts` line(s)
in `DEPLOY_KNOWN_HOSTS`. For a non-standard port the entry must use
`[<host>]:<port>`.

The deploy workflow never uses `sudo`: the deploy user runs Docker, creates
`~/bus-bot` (or `DEPLOY_PATH`), and manages its own files. The GHCR package must
stay publicly pullable, because the host pulls release images without a registry
token.

### Configure GitHub

Add these repository secrets in GitHub **Settings → Secrets and variables →
Actions → Secrets**:

| Secret | Value |
| --- | --- |
| `DEPLOY_HOST` | VPS hostname or IP address |
| `DEPLOY_SSH_KEY` | Private SSH key text, including the BEGIN/END lines |
| `DEPLOY_KNOWN_HOSTS` | Pinned host public key line(s) from `ssh-keyscan` |
| [BOT_TOKEN](../reference/configuration.md#bot_token) | Telegram bot token |
| [ADMIN_CHAT_ID](../reference/configuration.md#admin_chat_id) | Administrator chat id; also receives deployment notifications |
| [MONGODB_URL](../reference/configuration.md#mongodb_url) | MongoDB Atlas connection string |
| [ATLAS_TOKEN_KEY](../reference/configuration.md#atlas_token_key) | Fernet key material for Atlasbus tokens |

Add these repository variables in **Variables**:

| Variable | Value |
| --- | --- |
| `DEPLOY_USER` | Debian deploy user, for example `deploy` |
| `DEPLOY_PORT` | Optional SSH port; default `22` |
| `DEPLOY_PATH` | Optional absolute deploy directory; default `$HOME/bus-bot` for `DEPLOY_USER` |

Non-secret runtime settings can be overridden with repository variables named
exactly after a setting in [Configuration](../reference/configuration.md), for
example [LOG_LEVEL](../reference/configuration.md#log_level) or
[TIMEZONE](../reference/configuration.md#timezone). Variables are not encrypted:
never put tokens or passwords in them. The Compose file fixes
[ENVIRONMENT](../reference/configuration.md#environment)=`production`,
[DB_BACKEND](../reference/configuration.md#db_backend)=`mongodb`,
[DATABASE_PATH](../reference/configuration.md#database_path)=`/data/users.db`,
and `TZ=Europe/Minsk`.

The deploy workflow writes `.env` on the host on every rollout. Do not create or
edit `.env` on the host: the rendered file is authoritative and is backed up and
restored only for the duration of a failed rollout.

### Run the first rollout

Before the first rollout, allow the VPS public IP address in MongoDB Atlas
**Security → Network Access → IP Access List** for the cluster used by
[MONGODB_URL](../reference/configuration.md#mongodb_url). Without the allowlist
entry, the cluster rejects TLS handshakes with `tlsv1 alert internal error`.

Merge the deploy pipeline to `main`, then run the **Release** workflow on `main`
to publish the first release that contains `docker-compose.prod.yml` and
`scripts/deploy-production.sh`. Releases published before the deploy workflow
existed do not contain these files and cannot be deployed by the pipeline. A
successful Release dispatches the Deploy workflow automatically; confirm that
the `production` deployment succeeds and that the administrator receives the
Telegram notification.

The first rollout has no previous release to roll back to. If it fails, the
failed container and image are removed and the deployment is marked failed.

## Upgrade

The Deploy workflow runs on every new release tag after the Release workflow
finishes:

1. It resolves the target tag (`vX.Y`), rejects drafts and pre-releases, and
   creates a GitHub Deployment in the `production` environment with state
   `in_progress` on the release tag.
2. It checks out the release tag, renders `.env` from repository secrets and
   variables, and uploads the Compose file, deploy script, and `.env` to the host
   over SSH with host-key verification.
3. On the host, the deploy script takes an exclusive lock, checks Docker, the
   Compose plugin, and free disk space (at least 512 MB), records the current
   image, and backs up the current `.env` and Compose file.
4. It pulls `ghcr.io/maks-burlakof/bus-bot:vX.Y`, installs the new `.env` and
   Compose file, validates the Compose configuration, and starts the service.
5. It waits up to 180 seconds for the Docker healthcheck to report `healthy`,
   for the container log to contain `bot.connected` and `scheduler.started`
   (unless the scheduler is disabled), and then for 60 seconds without a
   container restart.
6. On success it removes all other `bus-bot` image tags from the host (only this
   repository, never global Docker prune), deletes temporary `.env` copies,
   marks the GitHub Deployment `success`, and sends the administrator a Telegram
   notification.
7. On failure it rolls back to the previous release image, Compose file, and
   `.env`, marks the GitHub Deployment `failure`, fails the workflow run, and
   notifies the administrator. See [Rollback](#rollback).

The host layout stays small:

```text
~/bus-bot/
├── docker-compose.prod.yml
├── .env                      # mode 600, rendered on every deploy
└── .deploy/
    ├── lock                  # flock held while a deploy runs
    ├── history.log           # sanitized deployment summaries
    ├── detail.log            # raw command output, mode 600
    ├── diagnostics-*.log     # bot logs captured on a failed rollout, mode 600
    └── runs/                 # per-run upload, result, and sanitized run log
```

Application data and logs live in the Docker named volume `bus-bot-prod-data`
mounted at `/data`, not in the deploy directory. The workflow logs are public
because the repository is public: they contain only sanitized status lines, not
`.env` values or raw bot logs.

To deploy manually from GitHub, run **Actions → Deploy → Run workflow** and
leave `tag` empty to deploy the latest published release. This is the retry path
when the automatic deployment failed. For a specific release or a rollback, set
`tag` to an existing stable tag:

```bash
gh workflow run deploy.yml --ref main
gh workflow run deploy.yml --ref main -f tag=v3.2
```

## Rollback

A failed rollout is rolled back automatically before the workflow finishes. The
script restores the previous image, Compose file, and `.env`, then verifies the
rolled-back container with the same health checks. If that verification fails
too, the workflow stays failed and leaves diagnostics on the host.

To roll back a release that deployed successfully but misbehaves later, run the
Deploy workflow with the previous release tag (the image is pulled from GHCR;
old images are not kept on the host). Rollback restores the image and
configuration only. The database is not backed up or restored, so an old image
that cannot work with data changed by a newer release fails its health check;
the deployment is then marked failed and the fix is a new release. Diagnostics
are written to `~/bus-bot/.deploy/diagnostics-<tag>-<timestamp>.log` with mode
600.

## Failure scenarios

| Scenario | Behavior |
| --- | --- |
| Missing secret or variable, invalid tag, unreachable host, failed SSH or failed host preflight | Fails before touching the running container; deployment is marked failed and the administrator is notified |
| Image pull fails or free disk space is below 512 MB | Existing container stays untouched; deployment is marked failed |
| Rendered Compose file is invalid | Previous Compose file and `.env` are restored; existing container is untouched |
| New container exits, never becomes healthy, misses startup log events, restarts, or exceeds 180 seconds | Automatic rollback to the previous image and configuration; deployment is marked failed |
| Rollback health check also fails | Deployment remains failed; diagnostics stay on the host; publish a new release to fix forward |
| First rollout fails | No previous release exists; the failed container and image are removed and the deployment is marked failed |
| Two deploy runs overlap | Actions `concurrency` serializes the workflow and a host `flock` rejects a second script with a clear failure |
| Workflow connection drops or is cancelled mid-run | The host script runs detached under `setsid` and finishes its rollback or cleanup; the next deploy waits for the host lock or fails cleanly |
| Host reboots | The container restarts because of `restart: unless-stopped`; the named data volume persists |

See the release process in [Release a version](release-a-version.md) and the
runtime concepts in [Architecture](../learn/architecture.md#application-lifecycle).
