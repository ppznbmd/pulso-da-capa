#!/usr/bin/env bash
# Builds the reader image, pushes it to ECR and records its digest in image.auto.tfvars,
# so the next `terraform apply` points every Lambda at it.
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
echo "image_digest = \"$DIGEST\"" > image.auto.tfvars
echo "pushed $REPO@$DIGEST"
