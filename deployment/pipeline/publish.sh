#!/usr/bin/env bash
set -euo pipefail

repository=${ECR_REPOSITORY_URI:-${HELPDESK_ECR_REPOSITORY_URI:?Set HELPDESK_ECR_REPOSITORY_URI on the Jenkins agent}}
if [[ ! $repository =~ ^[0-9]{12}\.dkr\.ecr\.([a-z0-9-]+)\.amazonaws\.com/[a-z0-9._/-]+$ ]]; then
    echo 'Expected a private ECR repository URI without a tag.' >&2
    exit 1
fi
region=${BASH_REMATCH[1]}
registry=${repository%%/*}
build_number=${BUILD_NUMBER:?Jenkins must provide BUILD_NUMBER}
if [[ ! $build_number =~ ^[1-9][0-9]*$ ]]; then
    echo 'Expected a positive Jenkins build number.' >&2
    exit 1
fi
studio_socket_port=${HELPDESK_STUDIO_SOCKET_PORT:-9000}
if [[ ! $studio_socket_port =~ ^[1-9][0-9]{0,4}$ ]] || (( studio_socket_port > 65535 )); then
    echo 'HELPDESK_STUDIO_SOCKET_PORT must be a port number between 1 and 65535.' >&2
    exit 1
fi
revision=$(git rev-parse HEAD)
ci_tag="ci-$build_number"
image="$repository:$ci_tag"
ecr_options=(--region "$region" --registry-id "${registry%%.*}" --repository-name "${repository#*/}")

rm -f helpdesk-image.txt
unused_tags=$(aws ecr batch-get-image "${ecr_options[@]}" \
    --image-ids "imageTag=$ci_tag" "imageTag=release-$build_number" \
    --query 'length(failures[?failureCode==`ImageNotFound`])' --output text)
if [[ $unused_tags != 2 ]]; then
    echo "Could not confirm both ECR tags are unused for build $build_number." >&2
    exit 1
fi
export DOCKER_CONFIG
DOCKER_CONFIG=$(mktemp -d)
trap 'rm -rf "$DOCKER_CONFIG"' EXIT

docker build --file Dockerfile.deployed \
    --build-arg "HELPDESK_STUDIO_SOCKET_PORT=$studio_socket_port" \
    --label "org.opencontainers.image.revision=$revision" \
    --label "com.oneture.jenkins.build-number=$build_number" --tag "$image" .
aws ecr get-login-password --region "$region" |
    docker login --username AWS --password-stdin "$registry"
docker push "$image"

digest=$(docker image inspect --format '{{range .RepoDigests}}{{println .}}{{end}}' "$image" |
    awk -v prefix="$repository@sha256:" 'index($0, prefix) == 1 && !found++ { print }')
if [[ ! ${digest#"$repository@"} =~ ^sha256:[a-f0-9]{64}$ ]]; then
    echo 'Docker did not report a digest for the published Helpdesk image.' >&2
    exit 1
fi
published=$(aws ecr batch-get-image "${ecr_options[@]}" --image-ids "imageTag=$ci_tag" \
    --query 'images[0].imageId.imageDigest' --output text)
if [[ $published != "${digest#"$repository@"}" ]]; then
    echo "The ECR tag $ci_tag does not point to the pushed digest." >&2
    exit 1
fi
printf '%s\n' "$digest" > helpdesk-image.txt
