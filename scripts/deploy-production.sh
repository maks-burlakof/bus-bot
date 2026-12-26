#!/usr/bin/env bash
# Deploy one Bus Bot release on the production VPS.
#
# Runs on the host as the deploy user, detached from the SSH session by the
# Deploy workflow. Inputs come from the environment:
#   DEPLOY_PATH       absolute path managed by the deploy pipeline
#   RUN_DIR           per-run directory with the incoming compose file, .env,
#                     the result file, and the sanitized run log
#   IMAGE_TAG         release tag (vMAJOR.MINOR)
#   IMAGE_REPOSITORY  container image repository
#
# Never print the rendered .env or raw container logs: workflow logs are public.
set -Eeuo pipefail

: "${DEPLOY_PATH:?DEPLOY_PATH is required}"
: "${RUN_DIR:?RUN_DIR is required}"
: "${IMAGE_TAG:?IMAGE_TAG is required}"
: "${IMAGE_REPOSITORY:?IMAGE_REPOSITORY is required}"

readonly CONTAINER_NAME="bus-bot-prod"
readonly PROJECT_NAME="bus-bot-prod"
readonly COMPOSE_FILE="docker-compose.prod.yml"
readonly ENV_FILE=".env"
readonly HEALTH_TIMEOUT="${HEALTH_TIMEOUT:-180}"
readonly STABILITY_SECONDS="${STABILITY_SECONDS:-60}"
readonly ROLLBACK_STABILITY_SECONDS="${ROLLBACK_STABILITY_SECONDS:-30}"
readonly MIN_FREE_MB="${MIN_FREE_MB:-512}"

cd "$DEPLOY_PATH"
umask 077
mkdir -p "$DEPLOY_PATH/.deploy/runs" "$RUN_DIR"

readonly DEPLOY_STATE_DIR="$DEPLOY_PATH/.deploy"
readonly DETAIL_LOG="$DEPLOY_STATE_DIR/detail.log"
readonly HISTORY_LOG="$DEPLOY_STATE_DIR/history.log"
readonly RESULT_FILE="$RUN_DIR/result"
readonly LOCK_FILE="$DEPLOY_STATE_DIR/lock"

NEW_IMAGE="$IMAGE_REPOSITORY:$IMAGE_TAG"
NEW_IMAGE_ID=""
PREVIOUS_IMAGE=""
PREVIOUS_IMAGE_ID=""
PREVIOUS_TAG=""
HAD_ENV=0
HAD_COMPOSE=0
CONFIG_SWAPPED=0
STARTED_NEW=0
FINAL_STATUS="failed"
ROLLBACK_STATUS="unknown"
MESSAGE="deployment failed"

log() { printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }
say() { log "$*"; log "$*" >> "$HISTORY_LOG" 2>/dev/null || true; }

write_result() {
  local tmp="${RESULT_FILE}.tmp"
  {
    printf 'status=%s\n' "$FINAL_STATUS"
    printf 'tag=%s\n' "$IMAGE_TAG"
    printf 'rollback=%s\n' "$ROLLBACK_STATUS"
    printf 'message=%s\n' "$MESSAGE"
    printf 'finished_at=%s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)"
  } > "$tmp"
  chmod 600 "$tmp" 2>/dev/null || true
  mv -f "$tmp" "$RESULT_FILE"
}

compose() {
  local tag="$1"
  shift
  IMAGE_REPOSITORY="$IMAGE_REPOSITORY" IMAGE_TAG="$tag" \
    docker compose -f "$COMPOSE_FILE" --env-file "$ENV_FILE" -p "$PROJECT_NAME" "$@"
}

save_diagnostics() {
  local reason="$1"
  local stamp safe_tag file
  stamp="$(date -u +%Y%m%dT%H%M%SZ)"
  safe_tag="$(printf '%s' "$IMAGE_TAG" | tr -c 'A-Za-z0-9._-' '_')"
  file="$DEPLOY_STATE_DIR/diagnostics-${safe_tag}-${stamp}.log"
  {
    printf 'reason=%s\n' "$reason"
    printf '%s\n' '--- inspect ---'
    docker inspect "$CONTAINER_NAME" 2>&1 || true
    printf '%s\n' '--- logs ---'
    docker logs --no-color "$CONTAINER_NAME" 2>&1 || true
    printf '%s\n' '--- compose ps ---'
    compose "$IMAGE_TAG" ps 2>&1 || true
  } > "$file" 2>&1 || true
  chmod 600 "$file" 2>/dev/null || true
  say "Diagnostics saved on host: $file"
}

restore_config() {
  local tmp_env="$DEPLOY_PATH/.env.restore"
  local tmp_compose="$DEPLOY_PATH/.compose.restore"
  if [ "$HAD_ENV" -eq 1 ]; then
    if ! cp -p "$RUN_DIR/env.previous" "$tmp_env"; then
      return 1
    fi
    chmod 600 "$tmp_env" 2>/dev/null || true
    if ! mv -f "$tmp_env" "$ENV_FILE"; then
      rm -f "$tmp_env" 2>/dev/null || true
      return 1
    fi
  else
    rm -f "$ENV_FILE"
  fi
  if [ "$HAD_COMPOSE" -eq 1 ]; then
    if ! cp -p "$RUN_DIR/compose.previous" "$tmp_compose"; then
      return 1
    fi
    if ! mv -f "$tmp_compose" "$COMPOSE_FILE"; then
      rm -f "$tmp_compose" 2>/dev/null || true
      return 1
    fi
  else
    rm -f "$COMPOSE_FILE"
  fi
}

cleanup_sensitive_temps() {
  rm -f \
    "$RUN_DIR/env.new" \
    "$RUN_DIR/env.previous" \
    "$RUN_DIR/compose.previous" \
    "$DEPLOY_PATH/.env.restore" \
    "$DEPLOY_PATH/.compose.restore" 2>/dev/null || true
}

cleanup_other_images() {
  local keep_ref="$NEW_IMAGE"
  local ref id
  while read -r ref id; do
    [ -n "$ref" ] || continue
    [ "$ref" = "$keep_ref" ] && continue
    if docker image rm "$ref" >>"$DETAIL_LOG" 2>&1; then
      say "Removed old image tag: $ref"
    fi
  done < <(docker image ls --no-trunc --format '{{.Repository}}:{{.Tag}} {{.ID}}' "$IMAGE_REPOSITORY" 2>/dev/null || true)
}

remove_failed_new_image() {
  [ -n "$NEW_IMAGE_ID" ] || return 0
  local running_id=""
  if running_id=$(docker inspect -f '{{.Image}}' "$CONTAINER_NAME" 2>/dev/null); then
    if [ "$running_id" = "$NEW_IMAGE_ID" ]; then
      return 0
    fi
  fi
  docker image rm -f "$NEW_IMAGE_ID" >>"$DETAIL_LOG" 2>&1 || true
}

wait_for_healthy() {
  local timeout="$1"
  local stability="$2"
  local deadline=$((SECONDS + timeout))
  local healthy_since=""
  local need_scheduler=1
  local state restarts health logs_started logs_scheduler

  if [ -f "$ENV_FILE" ] && grep -qE '^SCHEDULER_ENABLED=(false|0|no|False|FALSE)$' "$ENV_FILE"; then
    need_scheduler=0
  fi

  while [ "$SECONDS" -lt "$deadline" ]; do
    if ! state=$(docker inspect -f '{{.State.Status}}' "$CONTAINER_NAME" 2>/dev/null); then
      sleep 2
      continue
    fi
    case "$state" in
      exited|dead|removing) return 1 ;;
      running) ;;
      *)
        sleep 2
        continue
        ;;
    esac

    if ! restarts=$(docker inspect -f '{{.RestartCount}}' "$CONTAINER_NAME" 2>/dev/null); then
      sleep 2
      continue
    fi
    if [ "${restarts:-0}" -ne 0 ]; then
      return 1
    fi

    if ! health=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$CONTAINER_NAME" 2>/dev/null); then
      sleep 2
      continue
    fi
    if [ "$health" = "unhealthy" ]; then
      return 1
    fi

    if [ "$health" = "healthy" ]; then
      logs_started=0
      logs_scheduler=0
      if docker logs --no-color "$CONTAINER_NAME" 2>&1 | grep -F 'bot.connected' >/dev/null 2>&1; then
        logs_started=1
      fi
      if [ "$need_scheduler" -eq 1 ]; then
        if docker logs --no-color "$CONTAINER_NAME" 2>&1 | grep -F 'scheduler.started' >/dev/null 2>&1; then
          logs_scheduler=1
        fi
      else
        logs_scheduler=1
      fi
      if [ "$logs_started" -eq 1 ] && [ "$logs_scheduler" -eq 1 ]; then
        if [ -z "$healthy_since" ]; then
          healthy_since=$SECONDS
          say "Container is healthy; verifying stability for ${stability}s"
        fi
        if [ "$stability" -le 0 ] || [ $((SECONDS - healthy_since)) -ge "$stability" ]; then
          return 0
        fi
      fi
    fi
    sleep 3
  done
  return 1
}

rollback_after_failure() {
  local reason="$1"
  MESSAGE="$reason"
  trap '' INT TERM HUP
  trap - ERR
  set +e

  say "Deployment of $IMAGE_TAG failed: $reason"
  save_diagnostics "$reason"

  if [ "$STARTED_NEW" -eq 1 ]; then
    if [ -n "$PREVIOUS_IMAGE" ]; then
      say "Rolling back to $PREVIOUS_TAG"
      if restore_config; then
        if compose "$PREVIOUS_TAG" up -d --no-build --force-recreate --remove-orphans >>"$DETAIL_LOG" 2>&1; then
          if wait_for_healthy "$HEALTH_TIMEOUT" "$ROLLBACK_STABILITY_SECONDS"; then
            ROLLBACK_STATUS="success"
            say "Rollback to $PREVIOUS_TAG succeeded"
          else
            ROLLBACK_STATUS="failed"
            say "Rollback to $PREVIOUS_TAG failed health verification"
            save_diagnostics "rollback failed"
          fi
        else
          ROLLBACK_STATUS="failed"
          say "Rollback to $PREVIOUS_TAG could not start"
        fi
      else
        ROLLBACK_STATUS="failed"
        say "Could not restore previous configuration"
      fi
    else
      ROLLBACK_STATUS="none"
      compose "$IMAGE_TAG" down --remove-orphans >>"$DETAIL_LOG" 2>&1 || true
      say "No previous release image; failed container removed"
    fi
    remove_failed_new_image
  elif [ "$CONFIG_SWAPPED" -eq 1 ]; then
    if restore_config; then
      ROLLBACK_STATUS="not_needed"
      say "Restored previous configuration; running container was not touched"
    else
      ROLLBACK_STATUS="failed"
      say "Could not restore previous configuration"
    fi
    remove_failed_new_image
  else
    ROLLBACK_STATUS="not_needed"
    say "Previous container left untouched"
    remove_failed_new_image
  fi

  cleanup_sensitive_temps
  FINAL_STATUS="failed"
  write_result
  exit 1
}

on_error() {
  local rc="$1"
  local line="$2"
  trap - ERR
  rollback_after_failure "unexpected error at line ${line} (exit ${rc})"
}

main() {
  trap 'on_error "$?" "$LINENO"' ERR
  trap 'rollback_after_failure "interrupted by signal"' INT TERM HUP

  exec 9>"$LOCK_FILE"
  if ! flock -n 9; then
    trap - ERR INT TERM HUP
    FINAL_STATUS="failed"
    ROLLBACK_STATUS="unknown"
    MESSAGE="another deployment is already running"
    cleanup_sensitive_temps
    write_result
    say "Deployment skipped: another deployment is already running"
    exit 2
  fi

  find "$DEPLOY_STATE_DIR/runs" -mindepth 1 -maxdepth 1 -type d \
    ! -name "$(basename "$RUN_DIR")" -exec rm -rf -- {} + 2>/dev/null || true
  find "$DEPLOY_STATE_DIR" -maxdepth 1 -type f -name 'diagnostics-*.log' -mtime +30 -delete 2>/dev/null || true
  : > "$DETAIL_LOG"
  touch "$HISTORY_LOG"
  chmod 600 "$DETAIL_LOG" "$HISTORY_LOG" 2>/dev/null || true

  if ! printf '%s\n' "$IMAGE_TAG" | grep -Eq '^v[0-9]+\.[0-9]+(\.[0-9]+)?$'; then
    rollback_after_failure "invalid image tag"
  fi
  if ! printf '%s\n' "$IMAGE_REPOSITORY" | grep -Eq '^[a-z0-9][a-z0-9._/-]*$'; then
    rollback_after_failure "invalid image repository"
  fi

  local incoming
  for incoming in docker-compose.prod.yml.new env.new; do
    if [ ! -f "$RUN_DIR/$incoming" ]; then
      rollback_after_failure "missing incoming file $incoming"
    fi
  done

  if ! command -v docker >/dev/null 2>&1; then
    rollback_after_failure "docker is not installed"
  fi
  if ! command -v flock >/dev/null 2>&1; then
    rollback_after_failure "flock is not installed"
  fi
  if ! docker info >/dev/null 2>>"$DETAIL_LOG"; then
    rollback_after_failure "docker daemon is unavailable for the deploy user"
  fi
  if ! docker compose version >/dev/null 2>>"$DETAIL_LOG"; then
    rollback_after_failure "docker compose is unavailable"
  fi

  local available_mb
  if ! available_mb=$(df -Pm "$DEPLOY_PATH" | awk 'NR==2 {print $4}'); then
    rollback_after_failure "could not check free disk space"
  fi
  if ! printf '%s\n' "${available_mb:-}" | grep -Eq '^[0-9]+$'; then
    rollback_after_failure "could not parse free disk space"
  fi
  if [ "$available_mb" -lt "$MIN_FREE_MB" ]; then
    rollback_after_failure "not enough free disk space (${available_mb} MB < ${MIN_FREE_MB} MB)"
  fi

  if docker container inspect "$CONTAINER_NAME" >/dev/null 2>>"$DETAIL_LOG"; then
    if ! PREVIOUS_IMAGE=$(docker inspect -f '{{.Config.Image}}' "$CONTAINER_NAME" 2>>"$DETAIL_LOG"); then
      rollback_after_failure "could not read the current container image"
    fi
    case "$PREVIOUS_IMAGE" in
      "$IMAGE_REPOSITORY":*) PREVIOUS_TAG="${PREVIOUS_IMAGE#"$IMAGE_REPOSITORY":}" ;;
      *) rollback_after_failure "existing container $CONTAINER_NAME uses an unexpected image" ;;
    esac
    if ! printf '%s\n' "$PREVIOUS_TAG" | grep -Eq '^v[0-9]+\.[0-9]+(\.[0-9]+)?$'; then
      rollback_after_failure "existing container uses an unexpected tag"
    fi
    if ! PREVIOUS_IMAGE_ID=$(docker image inspect -f '{{.Id}}' "$PREVIOUS_IMAGE" 2>/dev/null); then
      rollback_after_failure "previous image is missing from the host"
    fi
  fi

  if [ -f "$ENV_FILE" ]; then
    cp -p "$ENV_FILE" "$RUN_DIR/env.previous"
    chmod 600 "$RUN_DIR/env.previous" 2>/dev/null || true
    HAD_ENV=1
  fi
  if [ -f "$COMPOSE_FILE" ]; then
    cp -p "$COMPOSE_FILE" "$RUN_DIR/compose.previous"
    HAD_COMPOSE=1
  fi

  say "Pulling $NEW_IMAGE"
  if ! docker pull "$NEW_IMAGE" >>"$DETAIL_LOG" 2>&1; then
    rollback_after_failure "failed to pull $NEW_IMAGE"
  fi
  if ! NEW_IMAGE_ID=$(docker image inspect -f '{{.Id}}' "$NEW_IMAGE" 2>>"$DETAIL_LOG"); then
    rollback_after_failure "pulled image is missing locally"
  fi

  CONFIG_SWAPPED=1
  chmod 600 "$RUN_DIR/env.new"
  if ! mv -f "$RUN_DIR/docker-compose.prod.yml.new" "$COMPOSE_FILE"; then
    rollback_after_failure "could not install the compose file"
  fi
  if ! mv -f "$RUN_DIR/env.new" "$ENV_FILE"; then
    rollback_after_failure "could not install the environment file"
  fi
  chmod 600 "$ENV_FILE"
  if ! compose "$IMAGE_TAG" config --quiet >>"$DETAIL_LOG" 2>&1; then
    rollback_after_failure "rendered configuration is invalid"
  fi

  say "Starting $IMAGE_TAG"
  STARTED_NEW=1
  if ! compose "$IMAGE_TAG" up -d --no-build --remove-orphans >>"$DETAIL_LOG" 2>&1; then
    rollback_after_failure "docker compose up failed"
  fi
  if ! wait_for_healthy "$HEALTH_TIMEOUT" "$STABILITY_SECONDS"; then
    rollback_after_failure "new container failed health verification"
  fi

  trap - ERR INT TERM HUP
  set +e
  say "Release $IMAGE_TAG is healthy and stable"
  cleanup_other_images
  cleanup_sensitive_temps
  FINAL_STATUS="success"
  ROLLBACK_STATUS="not_needed"
  MESSAGE="deployed $IMAGE_TAG"
  say "Deployment of $IMAGE_TAG succeeded"
  write_result
  exit 0
}

main "$@"
