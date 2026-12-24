#!/usr/bin/env bash
# Builds the reader image from the working tree and pushes it to ECR. Deploys normally
# go through the pipeline (push to main); this is for doing one by hand, and prints
# the command that points every Lambda at the new image.
set -euo pipefail
cd "$(dirname "$0")"

REGION=sa-east-1
REPO=$(terraform output -raw ecr_repository)
REGISTRY=${REPO%%/*}
META=$(mktemp)

aws ecr get-login-password --region "$REGION" | docker login --username AWS --password-stdin "$REGISTRY"

# --provenance=false: Lambda accepts only a plain image manifest, not an attestation index.
docker buildx build --platform linux/amd64 --provenance=false --push \
  --metadata-file "$META" -t "$REPO:latest" -f ../readers/Dockerfile ..

DIGEST=$(python3 -c "import json,sys; print(json.load(open(sys.argv[1]))['containerimage.digest'])" "$META")
rm -f "$META"
echo "pushed $REPO@$DIGEST"
echo "to deploy it: cd infra && terraform apply -var image_digest=$DIGEST"
