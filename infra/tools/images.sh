#!/usr/bin/env bash
set -euo pipefail

registry="ghcr.io/${GITHUB_REPOSITORY,,}"

pull() {
  if docker pull --quiet "$2"; then
    docker tag "$2" "$1"
  fi
}

# Pulled images already carry the registry tag, so only newly built ones are pushed.
push() {
  if ! docker image inspect "$2" > /dev/null 2>&1; then
    docker tag "$1" "$2"
    docker push --quiet "$2"
  fi
}

docker compose config --format json |
  jq -r '.services | to_entries[] | select(.value.build) | "\(.key) \(.value.build.context)"' |
  {
    while read -r service context; do
      tree=$(git -C "$context" rev-parse HEAD:./)
      "$1" "polyeats-$service" "$registry:$service-$tree" &
    done
    wait
  }
