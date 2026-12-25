#!/usr/bin/env bash
# Build a private, locally signed Pandary field-alpha distribution.  This is
# deliberately outside the production release workflow and never publishes a
# GitHub release or changes a tag.
set -Eeuo pipefail
umask 077

usage() {
  cat <<'EOF'
Usage:
  scripts/build-development-distribution.sh --registry HOST[:PORT]/NAMESPACE \
    --cosign-key PRIVATE_KEY --output NEW_DIRECTORY

Builds linux/amd64 application images from the exact clean checked-out commit,
pushes them to the supplied registry, signs their immutable digest references
with the supplied local Cosign private key, and writes a private development
distribution. The private key is never copied into the output or archive.
EOF
}

REGISTRY=""
COSIGN_KEY=""
OUTPUT=""
while (( $# )); do
  case "$1" in
    --registry) REGISTRY="${2:?--registry requires a value}"; shift ;;
    --cosign-key) COSIGN_KEY="${2:?--cosign-key requires a value}"; shift ;;
    --output) OUTPUT="${2:?--output requires a value}"; shift ;;
    --help|-h) usage; exit 0 ;;
    *) printf 'build-development-distribution: unknown option: %s\n' "$1" >&2; exit 2 ;;
  esac
  shift
done

[[ -n "$REGISTRY" && -n "$COSIGN_KEY" && -n "$OUTPUT" ]] || { usage >&2; exit 2; }
[[ "$REGISTRY" =~ ^[a-z0-9][a-z0-9./:_-]*[a-z0-9]$ ]] || {
  printf '%s\n' 'build-development-distribution: registry is unsafe' >&2
  exit 2
}
[[ -f "$COSIGN_KEY" && ! -L "$COSIGN_KEY" ]] || {
  printf '%s\n' 'build-development-distribution: Cosign private key is missing or unsafe' >&2
  exit 2
}
[[ $((8#$(stat -c '%a' "$COSIGN_KEY") & 8#077)) -eq 0 ]] || {
  printf '%s\n' 'build-development-distribution: Cosign private key must not be group/world accessible' >&2
  exit 2
}
[[ ! -e "$OUTPUT" && ! -L "$OUTPUT" ]] || {
  printf '%s\n' 'build-development-distribution: output directory must not already exist' >&2
  exit 2
}

ROOT="$(git rev-parse --show-toplevel)"
cd "$ROOT"
git diff --quiet
git diff --cached --quiet
[[ -z "$(git status --porcelain --untracked-files=all)" ]] || {
  printf '%s\n' 'build-development-distribution: working tree must be clean to identify one exact source commit' >&2
  exit 1
}
BRANCH="$(git symbolic-ref --quiet --short HEAD)" || {
  printf '%s\n' 'build-development-distribution: a checked-out branch is required' >&2
  exit 1
}
COMMIT="$(git rev-parse HEAD)"
[[ "$COMMIT" =~ ^[0-9a-f]{40}$ ]] || exit 1
[[ -z "$(git tag --points-at "$COMMIT")" ]] || {
  printf '%s\n' 'build-development-distribution: tagged commits use the production release path, not development distribution' >&2
  exit 1
}
for command_name in docker cosign python3 sha256sum stat tar git; do
  command -v "$command_name" >/dev/null 2>&1 || {
    printf 'build-development-distribution: required command is missing: %s\n' "$command_name" >&2
    exit 1
  }
done
docker buildx version >/dev/null
COSIGN_VERSION="$(cosign version --json | python3 -c 'import json,sys; value=json.load(sys.stdin).get("gitVersion"); print(value if isinstance(value,str) else "")')"
if [[ "$COSIGN_VERSION" =~ ^v?([0-9]+)\.([0-9]+)\.([0-9]+)([-+].*)?$ ]]; then
  COSIGN_MAJOR="${BASH_REMATCH[1]}"
  COSIGN_MINOR="${BASH_REMATCH[2]}"
  COSIGN_PATCH="${BASH_REMATCH[3]}"
else
  printf '%s\n' 'build-development-distribution: could not determine a supported Cosign version' >&2
  exit 1
fi
if (( 10#$COSIGN_MAJOR < 3 || (10#$COSIGN_MAJOR == 3 && 10#$COSIGN_MINOR < 1) || (10#$COSIGN_MAJOR == 3 && 10#$COSIGN_MINOR == 1 && 10#$COSIGN_PATCH < 3) )); then
  printf 'build-development-distribution: Cosign 3.1.3 or newer is required (found %s)\n' "$COSIGN_VERSION" >&2
  exit 1
fi

STAGING="$(mktemp -d)"
cleanup() { rm -rf -- "$STAGING"; }
trap cleanup EXIT
install -d -m 0700 "$OUTPUT"

image_digest() {
  local name="$1" dockerfile="$2" tag metadata digest
  tag="$REGISTRY/pandary-development-$name:$COMMIT"
  metadata="$(mktemp "$STAGING/$name-metadata.XXXXXX")"
  if ! docker buildx build --platform linux/amd64 --push --provenance=false \
    --metadata-file "$metadata" --file "$dockerfile" --tag "$tag" .; then
    printf 'build-development-distribution: %s image build failed\n' "$name" >&2
    return 1
  fi
  if ! digest="$(python3 - "$metadata" <<'PY'
import json
import re
import sys
from pathlib import Path

value = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")).get("containerimage.digest")
if not isinstance(value, str) or re.fullmatch(r"sha256:[0-9a-f]{64}", value) is None:
    raise SystemExit("Buildx did not return one immutable linux/amd64 image digest")
print(value)
PY
)"; then
    printf 'build-development-distribution: %s image metadata is invalid\n' "$name" >&2
    return 1
  fi
  rm -f -- "$metadata"
  printf '%s@%s\n' "$REGISTRY/pandary-development-$name" "$digest"
}

API_IMAGE="$(image_digest api infra/docker/api.Dockerfile)" || exit 1
WEB_IMAGE="$(image_digest web infra/docker/web.Dockerfile)" || exit 1
POSTGRES_IMAGE="$(image_digest postgres infra/docker/postgres.Dockerfile)" || exit 1
for image in "$API_IMAGE" "$WEB_IMAGE" "$POSTGRES_IMAGE"; do
  cosign sign --yes --key "$COSIGN_KEY" "$image"
done

VERSION="v0.0.0-dev.$COMMIT"
MANIFEST="$OUTPUT/pandary-development-$COMMIT.manifest.json"
ARCHIVE="$OUTPUT/pandary-development-$COMMIT.tar.gz"
CHECKSUMS="$OUTPUT/pandary-development-$COMMIT.SHA256SUMS"
python3 - "$MANIFEST" "$VERSION" "$COMMIT" "$API_IMAGE" "$WEB_IMAGE" "$POSTGRES_IMAGE" <<'PY'
import json
import sys
from pathlib import Path

manifest, version, commit, api, web, postgres = sys.argv[1:]
payload = {
    "schemaVersion": 1,
    "distributionMode": "development",
    "releaseVersion": version,
    "platforms": ["linux/amd64"],
    "provenance": {"repository": "lukaszliniewicz/pandary"},
    "source": {"commit": commit},
    "images": {
        "api": api,
        "web": web,
        "postgres": postgres,
        "caddy": "caddy:2.10.2-alpine@sha256:4c6e91c6ed0e2fa03efd5b44747b625fec79bc9cd06ac5235a779726618e530d",
        "valkey": "valkey/valkey:8.1.1-alpine@sha256:6a57d58c0a37cf7acc3045ac0fd6dd91be339774106ab4d9ca088013a096a99f",
    },
}
Path(manifest).write_text(json.dumps(payload, sort_keys=True, indent=2) + "\n", encoding="utf-8")
PY

ARCHIVE_ROOT="$STAGING/pandary-development-$COMMIT"
install -d -m 0755 "$ARCHIVE_ROOT/deploy/production/templates" "$ARCHIVE_ROOT/deploy/development" "$ARCHIVE_ROOT/docs"
install -m 0644 deploy/production/compose.yaml "$ARCHIVE_ROOT/deploy/production/compose.yaml"
install -m 0755 deploy/production/pandaryctl "$ARCHIVE_ROOT/deploy/production/pandaryctl"
install -m 0644 deploy/production/templates/*.template "$ARCHIVE_ROOT/deploy/production/templates/"
install -m 0755 deploy/development/pandary-devctl "$ARCHIVE_ROOT/deploy/development/pandary-devctl"
install -m 0644 docs/development-distribution.md "$ARCHIVE_ROOT/docs/development-distribution.md"
printf '%s\n' "$COMMIT" >"$ARCHIVE_ROOT/SOURCE_COMMIT"
tar -C "$STAGING" -czf "$ARCHIVE" "pandary-development-$COMMIT"

cosign public-key --key "$COSIGN_KEY" >"$OUTPUT/cosign.pub"
chmod 0644 "$OUTPUT/cosign.pub"
(cd "$OUTPUT" && sha256sum "$(basename "$MANIFEST")" "$(basename "$ARCHIVE")" >"$(basename "$CHECKSUMS")")
cosign sign-blob --yes --key "$COSIGN_KEY" --bundle "$MANIFEST.bundle" "$MANIFEST"
cosign sign-blob --yes --key "$COSIGN_KEY" --bundle "$CHECKSUMS.bundle" "$CHECKSUMS"

printf 'Development distribution created for branch %s at exact commit %s\n' "$BRANCH" "$COMMIT"
printf 'Artifacts: %s, %s, %s, and cosign.pub\n' "$ARCHIVE" "$MANIFEST" "$CHECKSUMS"
printf '%s\n' 'Keep the chosen registry reachable; the installed development lifecycle repulls exact digests for repair, upgrade, and restore.'
