#!/usr/bin/env bash
# Replace the video workers with the newest image, one at a time, without losing a video. The
# frameforge-workers service (written by server.sh) runs this as root after each deploy and at
# every start of the server.
#
# For each old worker: make its replacement, let the old one finish its video (which can take
# hours), start the replacement, and remove the old one only when the replacement is healthy. If it
# does not get healthy, the old worker is started again and no other worker is touched.
#
# Safe to run again at any moment: a run that was cut off (reboot, failure, a newer deploy) is
# finished by the next one (D-109).
#
# Exit codes: 0 all workers are up to date; 3 this version was rolled back or cannot be built, so
# running this again does not help; anything else: run it again.
set -euo pipefail
shopt -s inherit_errexit  # a failed docker command inside $(...) also ends the run
cd "$(dirname "$0")"

# How long a worker may take to finish its video. On the command as well as in the compose file,
# because a container keeps the limit it was created with (10 seconds before D-109). Keep equal to
# DRAIN_SECONDS in openmontage_worker/scaler.py.
DRAIN_SECONDS=14400
HEALTH_TRIES=60  # every 5 seconds: 5 minutes to get healthy

STATE="${WORKERS_STATE:-/var/lib/frameforge}"
DEPLOYED="$STATE/workers-deployed"        # server.sh touches it: older workers are replaced
PENDING="$STATE/workers-pending"          # server.sh was building the image
SIZE="$STATE/workers-count"               # the size of the pool while workers are replaced
ROLLED_BACK="$STATE/workers-rolled-back"  # has the time of the deploy that was rolled back
COMPOSE=(docker compose --env-file server.env -f docker-compose.server.yml --profile workers)

say() { echo "$(date -Is) $*"; }

# One run at a time.
exec 9>"${WORKERS_LOCK:-/run/lock/frameforge-update-workers.lock}"
flock 9

# Reads all worker containers, oldest first. A worker is old when it was created before the last
# deploy. It is well when it runs and its health check (if it has one) passes.
# Sets: TOTAL, RUNNING, WELL (numbers), OLD, OLD_DOWN (old, not running), OLD_UNWELL, NEW_UNWELL,
# UNUSED (old, never started), DOWN (any, not running) and NEWEST_NEW (ids).
look() {
  local ids rows="" created id status health since=0 at
  TOTAL=0 RUNNING=0 WELL=0 NEWEST_NEW=""
  OLD=() OLD_DOWN=() OLD_UNWELL=() NEW_UNWELL=() UNUSED=() DOWN=()
  if [ -e "$DEPLOYED" ]; then since="$(stat -c %Y "$DEPLOYED")"; fi
  ids="$(docker ps -aq --no-trunc \
    --filter label=com.docker.compose.project=frameforge \
    --filter label=com.docker.compose.service=openmontage-worker \
    --filter label=com.docker.compose.oneoff=False)"
  [ -n "$ids" ] || return 0
  # shellcheck disable=SC2086  # one argument per id
  rows="$(docker inspect -f \
    '{{.Created}} {{.Id}} {{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' \
    $ids | sort)"
  while read -r created id status health; do
    at="$(date -d "$created" +%s)"
    TOTAL=$((TOTAL + 1))
    local well=no
    if [ "$status" = running ]; then
      RUNNING=$((RUNNING + 1))
      case "$health" in healthy | none) well=yes WELL=$((WELL + 1)) ;; esac
    else
      DOWN+=("$id")
    fi
    if [ "$at" -ge "$since" ]; then
      NEWEST_NEW="$id"
      [ "$well" = yes ] || NEW_UNWELL+=("$id $status")
    elif [ "$status" = created ]; then
      UNUSED+=("$id")
    else
      OLD+=("$id")
      [ "$status" = running ] || OLD_DOWN+=("$id")
      [ "$well" = yes ] || OLD_UNWELL+=("$id")
    fi
  done <<<"$rows"
}

stop_and_remove() {
  docker stop -t "$DRAIN_SECONDS" "$1" >/dev/null
  docker rm "$1" >/dev/null
}

# Sets HEALTHY to yes or no.
wait_until_healthy() {
  local tries state
  HEALTHY=no
  for ((tries = 0; tries < HEALTH_TRIES; tries++)); do
    state="$(docker inspect -f \
      '{{.Created}} {{.Id}} {{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' \
      "$1")"
    case "$state" in *" running healthy" | *" running none") HEALTHY=yes && return 0 ;; esac
    sleep 5
  done
}

# Go on with the workers there were: start the stopped ones and end with exit code 3.
keep_the_old_version() {
  local id
  look
  # More workers than the pool has: the newest is the replacement that did not work.
  if [ "$TOTAL" -gt "$COUNT" ] && [ -n "$NEWEST_NEW" ]; then
    stop_and_remove "$NEWEST_NEW"
    look
  fi
  for id in "${DOWN[@]}"; do docker start "$id" >/dev/null; done
  rm -f "$SIZE"
  say "FAILED: $1. The video workers go on with the version they had. Fix it and deploy again."
  exit 3
}

# The size of the pool. Stopped workers count too: an earlier version of this script left them
# behind when it was cut off. The file has the size from before a run that was cut off.
look
COUNT=$((TOTAL - ${#UNUSED[@]}))
if [ -e "$SIZE" ]; then
  COUNT="$(cat "$SIZE")"
  [[ "$COUNT" =~ ^[0-9]+$ ]] || COUNT=$TOTAL
fi
[ "$COUNT" -ge "$RUNNING" ] || COUNT=$RUNNING
[ "$COUNT" -ge 1 ] || COUNT=1

if [ -e "$PENDING" ]; then
  say "the last deploy was cut off while it was building; building the video workers"
  "${COMPOSE[@]}" build openmontage-worker || keep_the_old_version "the video workers cannot be built"
  touch "$DEPLOYED"
  rm -f "$PENDING"
fi
if [ -e "$ROLLED_BACK" ] && [ "$(stat -c %.Y "$ROLLED_BACK")" = "$(stat -c %.Y "$DEPLOYED")" ]; then
  keep_the_old_version "the last deploy was rolled back"
fi
echo "$COUNT" >"$SIZE.new"
mv "$SIZE.new" "$SIZE"

while :; do
  look
  if [ "${#UNUSED[@]}" -gt 0 ]; then
    # Made for an earlier deploy and never started: it has the wrong image.
    docker rm "${UNUSED[0]}" >/dev/null
  elif [ "${#NEW_UNWELL[@]}" -gt 0 ]; then
    read -r NEW STATUS <<<"${NEW_UNWELL[0]}"
    HEALTHY=yes
    if [ "$STATUS" = created ] || [ "$STATUS" = exited ]; then
      if [ "$TOTAL" -gt "$COUNT" ] && [ "${#OLD[@]}" -gt 0 ] && [ "${#OLD_DOWN[@]}" -eq 0 ]; then
        # Always the oldest: after a cut-off run that is the one already told to stop, so there
        # are never two on their way out.
        say "replacing worker ${OLD[0]:0:12}; it finishes its current video first"
        docker stop -t "$DRAIN_SECONDS" "${OLD[0]}" >/dev/null
        OLD_DOWN=("${OLD[0]}")
      fi
      docker start "$NEW" >/dev/null || HEALTHY=no
    fi
    [ "$HEALTHY" = no ] || wait_until_healthy "$NEW"
    [ "$HEALTHY" = no ] || continue
    say "the new worker ${NEW:0:12} does not get healthy; its last log lines:"
    docker logs --tail 40 "$NEW" 2>&1 || true
    if [ "${#OLD_DOWN[@]}" -eq 0 ]; then
      say "FAILED: worker ${NEW:0:12} is not healthy and there is no old worker to go back to"
      exit 1
    fi
    touch -r "$DEPLOYED" "$ROLLED_BACK"
    keep_the_old_version "the new version does not start"
  elif [ "${#OLD_UNWELL[@]}" -gt 0 ] && [ "$WELL" -ge "$COUNT" ]; then
    # Its replacement is healthy.
    if [ "${#OLD_DOWN[@]}" -gt 0 ]; then
      docker rm "${OLD_DOWN[0]}" >/dev/null
    else
      stop_and_remove "${OLD_UNWELL[0]}"
    fi
  elif [ "${#OLD[@]}" -gt 0 ] || [ "$TOTAL" -lt "$COUNT" ]; then
    # Made before any worker is stopped, so if this fails, all of them go on.
    "${COMPOSE[@]}" up -d --no-start --no-build --no-deps --no-recreate \
      --scale "openmontage-worker=$((TOTAL + 1))" openmontage-worker
  else
    break
  fi
done
rm -f "$SIZE"
say "all $COUNT video worker(s) are up to date"
