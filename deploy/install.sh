#!/usr/bin/env bash
# Installs Pandary Server on this machine, or upgrades the one that is here:
#
#   curl -fLO https://github.com/lukaszliniewicz/pandary/releases/latest/download/install.sh
#   sudo bash install.sh
#
# It downloads one release, checks that the project's own release workflow signed it, unpacks it
# and hands over to pandaryctl, which does the installing. Pandary goes to /opt/pandary,
# /etc/pandary, /var/lib/pandary and /var/backups/pandary, and nowhere else.
set -Eeuo pipefail
umask 077

readonly REPOSITORY="lukaszliniewicz/pandary"
readonly GUIDE="https://github.com/$REPOSITORY/blob/main/docs/server-installation.md"
readonly COSIGN_IMAGE="ghcr.io/sigstore/cosign/cosign:v3.1.3@sha256:9e5c2f2edc34351160407ca3416c61855bdf9403c3c5936e0f0be7fc261611b8"
readonly CONFIG_DIR="${PANDARY_CONFIG_DIR:-/etc/pandary}"

VERSION=""
ADDRESS=""
DOMAIN=""
PROXY_DOMAIN=""
SOURCE=""
WORK=""

usage() {
  cat <<EOF
Usage: sudo bash install.sh [options]

Without options Pandary is installed for your home network at https://pandary.local.
Run it again with a newer release to upgrade; a full backup is made first.

  --address NAME      Another address for the home network: a .local name, a name your
                      router knows, or this machine's IP address.
  --domain NAME       Use a public domain with a Let's Encrypt certificate. The domain must
                      already point here, and ports 80 and 443 must be open to the Internet.
  --behind-proxy NAME Use a public domain that your own web server on this machine serves.
                      Set that server up first: $GUIDE
  --version VERSION   Install this release instead of the latest one.
  --from DIRECTORY    Use release files you have already downloaded.
  --help              Show this text.
EOF
}

say() { printf '%s\n' "$*"; }
die() { printf 'install.sh: %s\n' "$*" >&2; exit 1; }

read_options() {
  while (( $# > 0 )); do
    case "$1" in
      --address) ADDRESS="${2:?--address needs a name}"; shift ;;
      --domain) DOMAIN="${2:?--domain needs a name}"; shift ;;
      --behind-proxy) PROXY_DOMAIN="${2:?--behind-proxy needs a name}"; shift ;;
      --version) VERSION="${2:?--version needs a version}"; shift ;;
      --from) SOURCE="$(cd "${2:?--from needs a directory}" && pwd)"; shift ;;
      --help|-h) usage; exit 0 ;;
      *) usage >&2; die "unknown option: $1" ;;
    esac
    shift
  done
  [[ -z "$DOMAIN" || -z "$PROXY_DOMAIN" ]] || die "use either --domain or --behind-proxy"
  VERSION="${VERSION#v}"
}

package_command() {
  local family
  family="$(sed -n 's/^ID\(_LIKE\)\{0,1\}=//p' /etc/os-release 2>/dev/null | tr -d '"' | tr '\n' ' ')" || family=""
  case " $family " in
    *" debian "*|*" ubuntu "*) printf 'sudo apt install' ;;
    *" fedora "*|*" rhel "*) printf 'sudo dnf install' ;;
    *" arch "*) printf 'sudo pacman -S' ;;
    *" suse "*|*" opensuse "*) printf 'sudo zypper install' ;;
    *) printf 'install these packages:' ;;
  esac
}

# Says everything that is missing at once, instead of one thing per attempt.
check_machine() {
  local name packages=() problems=()
  [[ "$(uname -s)" == "Linux" ]] || die "Pandary Server runs on Linux, and on Windows inside WSL2: $GUIDE"
  [[ "$(uname -m)" == "x86_64" ]] || die "there are only x86_64 images for now, and this machine is $(uname -m)"
  for name in curl openssl python3 tar; do
    type -P "$name" >/dev/null || packages+=("$name")
  done
  type -P flock setsid >/dev/null || packages+=("util-linux")
  if (( ${#packages[@]} > 0 )); then
    problems+=("Some tools are missing. Install them with: $(package_command) ${packages[*]}")
  fi
  if type -P python3 >/dev/null && ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
    problems+=("Python 3.11 or newer is needed as python3, and this is $(python3 --version 2>&1 || true).")
  fi
  if ! type -P docker >/dev/null; then
    problems+=("Docker is missing. Install Docker Engine: https://docs.docker.com/engine/install/")
  elif ! docker info >/dev/null 2>&1; then
    problems+=("Docker does not answer. Start it with: sudo systemctl enable --now docker")
  elif ! docker compose version >/dev/null 2>&1; then
    problems+=("Docker Compose v2 is missing: https://docs.docker.com/compose/install/linux/")
  fi
  if [[ "$(docker info --format '{{.SecurityOptions}}' 2>/dev/null)" =~ name=(rootless|userns) ]]; then
    problems+=("Docker runs rootless or with remapped users, which cannot read Pandary's protected files. Use Docker Compose behind your own proxy instead: $GUIDE")
  fi
  if (( ${#problems[@]} > 0 )); then
    say "This machine is not ready yet:"
    printf '  - %s\n' "${problems[@]}"
    exit 1
  fi
}

find_version() {
  local release
  if [[ -z "$VERSION" && -n "$SOURCE" ]]; then
    release="$(find "$SOURCE" -maxdepth 1 -name 'pandary-release-v*.manifest.json')"
    [[ -n "$release" && "$release" != *$'\n'* ]] || die "$SOURCE must hold the files of exactly one release"
    release="${release##*/pandary-release-v}"
    VERSION="${release%.manifest.json}"
  elif [[ -z "$VERSION" ]]; then
    release="$(curl -fsSL --proto '=https' -o /dev/null -w '%{url_effective}' "https://github.com/$REPOSITORY/releases/latest")" \
      || die "could not reach GitHub to find the latest release"
    VERSION="${release##*/tag/v}"
  fi
  [[ "$VERSION" =~ ^[0-9]+\.[0-9]+\.[0-9]+(-(alpha|beta|rc)\.[0-9]+)?$ ]] || die "not a Pandary version: $VERSION"
}

fetch_release() {
  local name
  for name in "pandary-server-v$VERSION.tar.gz" "pandary-release-v$VERSION".{manifest.json,manifest.json.bundle,SHA256SUMS,SHA256SUMS.bundle}; do
    if [[ -n "$SOURCE" ]]; then
      [[ -f "$SOURCE/$name" ]] || die "$SOURCE has no $name"
      cp -- "$SOURCE/$name" "$WORK/$name"
    else
      curl -fL --proto '=https' --tlsv1.2 --progress-bar -o "$WORK/$name" \
        "https://github.com/$REPOSITORY/releases/download/v$VERSION/$name" || die "could not download $name"
    fi
  done
}

verify_signature() {
  local file="$1" options
  options=(verify-blob --bundle "$file.bundle"
    --certificate-identity "https://github.com/$REPOSITORY/.github/workflows/release.yml@refs/tags/v$VERSION"
    --certificate-oidc-issuer https://token.actions.githubusercontent.com "$file")
  docker run --rm --user 0:0 --read-only --cap-drop ALL --cap-add DAC_READ_SEARCH \
    --security-opt no-new-privileges --security-opt label=disable \
    --tmpfs /home/cosign --env HOME=/home/cosign \
    --volume "$file:$file:ro" --volume "$file.bundle:$file.bundle:ro" \
    "$COSIGN_IMAGE" "${options[@]}"
}

verify_release() {
  local sums="$WORK/pandary-release-v$VERSION.SHA256SUMS" name expected
  verify_signature "$sums" || die "the signature is not from Pandary's release workflow; nothing was installed"
  for name in "pandary-server-v$VERSION.tar.gz" "pandary-release-v$VERSION.manifest.json"; do
    expected="$(awk -v name="$name" '$2 == name {print $1}' "$sums")"
    [[ -n "$expected" && "$expected" == "$(sha256sum "$WORK/$name" | awk '{print $1}')" ]] \
      || die "$name does not match the signed checksum; nothing was installed"
  done
}

# What an earlier run wrote down, also one that did not finish.
recorded() {
  [[ -f "$CONFIG_DIR/runtime.env" ]] || return 0
  sed -n "s/^$1=//p" "$CONFIG_DIR/runtime.env"
}

is_older() {
  python3 - "$1" "$2" <<'PY'
import sys


def order(version):
    numbers, _, phase = version.partition("-")
    # A final release comes after its alpha, beta and rc.
    name, _, count = phase.partition(".")
    return [int(part) for part in numbers.split(".")], name or "~", int(count or 0)


sys.exit(not order(sys.argv[1]) < order(sys.argv[2]))
PY
}

wanted_origin() {
  if [[ -n "$DOMAIN$PROXY_DOMAIN$ADDRESS" ]]; then printf 'https://%s' "${DOMAIN:-${PROXY_DOMAIN:-$ADDRESS}}"; fi
}

# Another device may already have the name; two would take turns answering to it.
check_address_is_free() {
  local found name="${ADDRESS:-pandary.local}"
  [[ "$name" == *.local ]] || return 0
  found="$(getent ahostsv4 "$name" 2>/dev/null | awk 'NR == 1 {print $1}')" || true
  [[ -z "$found" || " $(hostname -I 2>/dev/null) 127.0.0.1 127.0.1.1 " == *" $found "* ]] \
    || die "another device ($found) already answers to $name; choose a different name with --address"
}

install_options() {
  local mode origin
  mode="$(recorded PANDARY_TLS_MODE)"
  origin="$(recorded PANDARY_PUBLIC_ORIGIN)"
  if [[ -z "$(wanted_origin)" && -n "$mode" && -n "$origin" ]]; then
    # An installation that did not finish goes on with the address it was given.
    printf '%s\n' --tls-mode "$mode" --public-origin "$origin"
  elif [[ -n "$DOMAIN" ]]; then
    printf '%s\n' --tls-mode public --public-origin "https://$DOMAIN"
  elif [[ -n "$PROXY_DOMAIN" ]]; then
    printf '%s\n' --tls-mode external --public-origin "https://$PROXY_DOMAIN"
  else
    printf '%s\n' --tls-mode internal --public-origin "https://${ADDRESS:-pandary.local}"
  fi
  # Multicast does not leave a WSL machine, so nothing on the network would hear it.
  if grep -qi microsoft /proc/version 2>/dev/null; then printf '%s\n' --disable-discovery; fi
}

main() {
  local current origin finished="" bundle manifest release options
  read_options "$@"
  (( EUID == 0 )) || die "run it with sudo: sudo bash install.sh"
  check_machine
  find_version
  current="$(recorded PANDARY_RELEASE_VERSION)"
  current="${current#v}"
  if [[ -e "$CONFIG_DIR/.key-lifecycle-v2-initialized" ]]; then
    finished=1
    origin="$(recorded PANDARY_PUBLIC_ORIGIN)"
    [[ -z "$(wanted_origin)" || "$(wanted_origin)" == "$origin" ]] \
      || die "Pandary is installed at $origin, and an installation cannot change its address. Leave the option out to upgrade."
    if [[ "$current" == "$VERSION" ]]; then
      say "Pandary $VERSION is already installed at $origin. If it does not work, run: sudo pandaryctl doctor"
      exit 0
    fi
    ! is_older "$VERSION" "$current" \
      || die "Pandary $current is installed, which is newer than $VERSION. To go back, restore a backup from before the upgrade: sudo pandaryctl rollback"
  fi

  WORK="$(mktemp -d)"
  trap 'rm -rf -- "$WORK"' EXIT
  say "Fetching Pandary $VERSION"
  fetch_release
  say "Checking its signature"
  verify_release
  tar -xzf "$WORK/pandary-server-v$VERSION.tar.gz" -C "$WORK" --no-same-owner
  bundle="$WORK/pandary-server-v$VERSION/deploy/production/pandaryctl"
  manifest="$WORK/pandary-release-v$VERSION.manifest.json"
  release=(--manifest "$manifest" --manifest-sha256 "$(sha256sum "$manifest" | awk '{print $1}')")

  if [[ -n "$finished" ]]; then
    say "Upgrading from $current, after a full backup"
    bash "$bundle" upgrade "${release[@]}"
    return
  fi
  mapfile -t options < <(install_options)
  if [[ -z "$current" ]]; then
    [[ -n "$DOMAIN$PROXY_DOMAIN" ]] || check_address_is_free
    bash "$bundle" preflight "${options[@]}"
  fi
  bash "$bundle" install "${release[@]}" "${options[@]}"
}

main "$@"
