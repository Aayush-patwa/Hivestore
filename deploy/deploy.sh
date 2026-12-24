#!/usr/bin/env bash
# Zero-touch deploy with automatic rollback. Called by CI over SSH:  TAG=<git sha> IMAGE_PREFIX=ghcr.io/you/repo ./deploy.sh
set -euo pipefail
cd "$(dirname "$0")"

: "${TAG:?TAG is required}"
: "${IMAGE_PREFIX:?IMAGE_PREFIX is required}"
export IMAGE_PREFIX
COMPOSE="docker compose -f docker-compose.prod.yml"
PREV_TAG="$(cat .deployed_tag 2>/dev/null || true)"

healthy() {
  curl -fsS --max-time 4 http://127.0.0.1:8080/health | grep -q '"status":"ok"'
}

echo "==> deploying ${TAG} (previous: ${PREV_TAG:-none})"
TAG="$TAG" $COMPOSE pull
TAG="$TAG" $COMPOSE up -d --remove-orphans

for i in $(seq 1 40); do
  if healthy; then
    echo "$TAG" > .deployed_tag
    docker image prune -f >/dev/null
    echo "==> healthy after ~$((i * 3))s, deploy ${TAG} complete"
    exit 0
  fi
  sleep 3
done

echo "!! ${TAG} failed its health check"
$COMPOSE logs --tail=60 coordinator || true
if [ -n "$PREV_TAG" ]; then
  echo "==> rolling back to ${PREV_TAG}"
  TAG="$PREV_TAG" $COMPOSE up -d --remove-orphans
  for i in $(seq 1 20); do healthy && { echo "==> rollback healthy"; break; }; sleep 3; done
else
  echo "==> no previous release to roll back to"
fi
exit 1
