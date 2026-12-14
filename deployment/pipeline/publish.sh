#!/usr/bin/env bash
set -euo pipefail

repository=${ECR_REPOSITORY_URI:-${HELPDESK_ECR_REPOSITORY_URI:?Set HELPDESK_ECR_REPOSITORY_URI on the Jenkins agent}}
if [[ ! $repository =~ ^[0-9]{12}\.dkr\.ecr\.([a-z0-9-]+)\.amazonaws\.com/[a-z0-9._/-]+$ ]]; then
    echo 'Expected a private ECR repository URI without a tag.' >&2
    exit 1
fi
region=${BASH_REMATCH[1]}
registry=${repository%%/*}
studio_socket_port=${HELPDESK_STUDIO_SOCKET_PORT:-9000}
if [[ ! $studio_socket_port =~ ^[1-9][0-9]{0,4}$ ]] || (( studio_socket_port > 65535 )); then
    echo 'HELPDESK_STUDIO_SOCKET_PORT must be a port number between 1 and 65535.' >&2
    exit 1
fi
revision=$(git rev-parse HEAD)
read -r release_id < /proc/sys/kernel/random/uuid
image="$repository:$revision-$release_id"

rm -f helpdesk-image.txt
export DOCKER_CONFIG
DOCKER_CONFIG=$(mktemp -d)
trap 'rm -rf "$DOCKER_CONFIG"' EXIT

docker build --file Dockerfile.deployed \
    --build-arg "HELPDESK_STUDIO_SOCKET_PORT=$studio_socket_port" \
    --label "org.opencontainers.image.revision=$revision" --tag "$image" .
aws ecr get-login-password --region "$region" |
    docker login --username AWS --password-stdin "$registry"
docker push "$image"

digest=$(docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$image" |
    awk -v prefix="$repository@sha256:" 'index($0, prefix) == 1 && !found++ { print }')
if [[ ! ${digest#"$repository@"} =~ ^sha256:[a-f0-9]{64}$ ]]; then
    echo 'Docker did not report a digest for the published Helpdesk image.' >&2
    exit 1
fi
printf '%s\n' "$digest" > helpdesk-image.txt
