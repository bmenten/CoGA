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
FROM python:3.12@sha256:b6c8b3cdda79aab46623f5a2c4a2262cc0f01d430dd5aab7f704c6f39d4bb1ba AS python

# generate-sbom.sh: the frontend's SBOM, outside CI (CI runs it --native).
FROM node:22@sha256:a9d1a8d55c021ed343f07bf360b214da01a663c00e1ea1ab925e64b296611a31 AS node

# The GCS emulator of the smoke job (.github/workflows/ci.yml) and of
# backend/tests/integration/test_gcs_storage_integration.py.
FROM fsouza/fake-gcs-server:1.56.1@sha256:797ce226d62f947c009dc40246b30cfb456b8473d8241407f9d6f2c04e4d69ef AS fake-gcs-server

# The builder that ci/cloudbuild.backend.yaml and ci/cloudbuild.frontend.yaml run.
FROM gcr.io/cloud-builders/docker:20.10.24@sha256:4af50b51722e82fc3455448de14935a8d9086d4df84260c51cc9ff98f3b4f72d AS cloud-build-docker

# The Terraform version .github/workflows/build.yml installs (terraform_version).
FROM hashicorp/terraform:1.17.3@sha256:6d6999dfef9c3b8c2e2b34bd13cd8c5f856b17565933d505c62add4893891a0f AS terraform

# The metrics collector beside the backend on Cloud Run (terraform/variables.tf,
# metrics_collector_image).
FROM us-docker.pkg.dev/cloud-ops-agents-artifacts/google-cloud-opentelemetry-collector/otelcol-google:0.166.0@sha256:0636f9e9b777de1ac52107ee3d527ba01ac58667b609638cccaa80d7e9c916f8 AS metrics-collector
