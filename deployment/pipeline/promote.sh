#!/usr/bin/env bash
set -euo pipefail

repository=${ECR_REPOSITORY_URI:-${HELPDESK_ECR_REPOSITORY_URI:?Set HELPDESK_ECR_REPOSITORY_URI on the Jenkins agent}}
image=${1:?Provide the deployed image digest}
build_number=${BUILD_NUMBER:?Jenkins must provide BUILD_NUMBER}

if [[ ! $repository =~ ^([0-9]{12})\.dkr\.ecr\.([a-z0-9-]+)\.amazonaws\.com/([a-z0-9._/-]+)$ ]]; then
    echo 'Expected a private ECR repository URI without a tag.' >&2
    exit 1
fi
ecr_options=(--registry-id "${BASH_REMATCH[1]}" --region "${BASH_REMATCH[2]}" --repository-name "${BASH_REMATCH[3]}")
digest=${image#"$repository@"}
if [[ $image != "$repository@"* || ! $digest =~ ^sha256:[a-f0-9]{64}$ || ! $build_number =~ ^[1-9][0-9]*$ ]]; then
    echo 'Expected a digest from the configured ECR repository and a positive Jenkins build number.' >&2
    exit 1
fi

ci_tag="ci-$build_number"
release_tag="release-$build_number"

tag_digest() {
    aws ecr batch-get-image "${ecr_options[@]}" --image-ids "imageTag=$1" \
        --query 'images[0].imageId.imageDigest || failures[0].failureCode' --output text
}

ci_digest=$(tag_digest "$ci_tag")
release_digest=$(tag_digest "$release_tag")
# Reverse a partial promotion only after the application has been restored.
if [[ ${2:-} == --undo ]]; then
    if [[ $release_digest == ImageNotFound ]]; then exit 0; fi
    [[ $release_digest == "$digest" ]]
    if [[ $ci_digest == ImageNotFound ]]; then
        manifest=$(aws ecr batch-get-image "${ecr_options[@]}" --image-ids "imageDigest=$digest" \
            --query 'images[0].imageManifest' --output text)
        [[ -n $manifest && $manifest != None ]]
        aws ecr put-image "${ecr_options[@]}" --image-tag "$ci_tag" \
            --image-digest "$digest" --image-manifest "$manifest" >/dev/null
    fi
    [[ $(tag_digest "$ci_tag") == "$digest" ]]
    aws ecr batch-delete-image "${ecr_options[@]}" --image-ids "imageTag=$release_tag" >/dev/null
    [[ $(tag_digest "$release_tag") == ImageNotFound ]]
    exit 0
fi

if [[ $ci_digest == ImageNotFound && $release_digest == "$digest" ]]; then
    printf 'Release already recorded as %s:%s (%s)\n' "$repository" "$release_tag" "$digest"
    exit 0
fi

if [[ $ci_digest != "$digest" ]]; then
    echo "The CI tag $ci_tag could not be verified against the deployed digest." >&2
    exit 1
fi
if [[ $release_digest == ImageNotFound ]]; then
    manifest=$(aws ecr batch-get-image "${ecr_options[@]}" --image-ids "imageDigest=$digest" \
        --query 'images[0].imageManifest' --output text)
    if [[ -z $manifest || $manifest == None ]]; then
        echo 'ECR did not return a manifest for the deployed digest.' >&2
        exit 1
    fi
    aws ecr put-image "${ecr_options[@]}" --image-tag "$release_tag" \
        --image-digest "$digest" --image-manifest "$manifest" >/dev/null
elif [[ $release_digest != "$digest" ]]; then
    echo "The release tag $release_tag could not be verified against the deployed digest." >&2
    exit 1
fi

if [[ $(tag_digest "$release_tag") != "$digest" || $(tag_digest "$ci_tag") != "$digest" ]]; then
    echo 'ECR tags could not be verified. The CI tag was kept.' >&2
    exit 1
fi

# Use the tag only. A delete by digest removes the image and all its tags.
failures=$(aws ecr batch-delete-image "${ecr_options[@]}" --image-ids "imageTag=$ci_tag" \
    --query 'length(failures)' --output text)
if [[ $failures != 0 && $(tag_digest "$ci_tag") != ImageNotFound ]]; then
    echo "ECR did not remove $ci_tag. The verified release tag is still present." >&2
    exit 1
fi
if [[ $(tag_digest "$release_tag") != "$digest" || $(tag_digest "$ci_tag") != ImageNotFound ]]; then
    echo 'ECR promotion could not be verified after deleting the CI tag.' >&2
    exit 1
fi
printf 'Promoted %s:%s (%s)\n' "$repository" "$release_tag" "$digest"
