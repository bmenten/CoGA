# The container images CoGA runs that none of its own Dockerfiles or compose files names,
# each pinned by tag and digest on a FROM line of its own, so that Dependabot's docker
# ecosystem refreshes them (.github/dependabot.yml, directory /ci). Nothing builds this file.
#
# - scripts/*.sh read their image from here (scripts/pinned-image.sh): a refresh reaches
#   them as it merges.
# - The CI workflow (fake-gcs-server), the Cloud Build configs (the builder), the build
#   workflow (the Terraform version) and the Terraform variables (the metrics collector)
#   name theirs in their own files. backend/tests/test_pinned_images.py fails until each
#   names what this file pins, so a Dependabot pull request shows what to move with it;
#   a workflow file is the owner's to change.
#
# Dependabot proposes a new digest for each tag here. It proposes a new version only for
# fake-gcs-server and Terraform (no major): a new Python, Node, builder or collector line is
# a change of its own.

# compile-requirements.sh, verify-requirements.sh and generate-sbom.sh: the Python the
# backend locks are compiled and checked with (linux/amd64).
FROM python:3.12@sha256:6a5147c10864953ec4f0bfb231392018cf6eef451f6226a1355f8009864d4a31 AS python

# generate-sbom.sh: the frontend's SBOM, outside CI (CI runs it --native).
FROM node:22@sha256:9e8b1147e80ab337b0f2f41bfac690fea276ca07260da6131096cee403152d63 AS node

# The GCS emulator of the smoke job (.github/workflows/ci.yml) and of
# backend/tests/integration/test_gcs_storage_integration.py.
FROM fsouza/fake-gcs-server:1.56.1@sha256:797ce226d62f947c009dc40246b30cfb456b8473d8241407f9d6f2c04e4d69ef AS fake-gcs-server

# The builder that ci/cloudbuild.backend.yaml and ci/cloudbuild.frontend.yaml run.
FROM gcr.io/cloud-builders/docker:20.10.24@sha256:437b6f5371dbf48293e0c5188fb2fe2a3ac2413359b643dcff6d24c099dc7dc6 AS cloud-build-docker

# The Terraform version .github/workflows/build.yml installs (terraform_version).
FROM hashicorp/terraform:1.17.3@sha256:6d6999dfef9c3b8c2e2b34bd13cd8c5f856b17565933d505c62add4893891a0f AS terraform

# The metrics collector beside the backend on Cloud Run (terraform/variables.tf,
# metrics_collector_image).
FROM us-docker.pkg.dev/cloud-ops-agents-artifacts/google-cloud-opentelemetry-collector/otelcol-google:0.167.0@sha256:6281d9f9154aa582455b57630804ffd293cd409f7e06a548b8ea3c4e75382549 AS metrics-collector
