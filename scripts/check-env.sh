#!/usr/bin/env sh
set -eu

usage() {
    cat <<'EOF'
Usage: sh scripts/check-env.sh [--containers] [--android]

Validate the read-only Pandary development-toolchain prerequisites.

Core checks never create a project virtual environment or install dependencies.
Use --containers to also check Docker and Docker Compose. Use --android to check
the Android/JDK/SDK toolchain.
EOF
}

require_command() {
    if ! command -v "$1" >/dev/null 2>&1; then
        echo "Required command '$1' was not found on PATH." >&2
        exit 1
    fi
}

require_directory() {
    if [ ! -d "$1" ]; then
        echo "$2" >&2
        exit 1
    fi
}

containers=false
android=false

while [ "$#" -gt 0 ]; do
    case "$1" in
        --containers) containers=true ;;
        --android) android=true ;;
        --help|-h)
            usage
            exit 0
            ;;
        *)
            echo "Unknown option: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
    shift
done

# Keep checks that do not need uv ahead of the Python lookup. In particular, do not
# use `uv run` here: it may create .venv or resolve the workspace on a new machine.
require_command git
require_command node
require_command pnpm
require_command uv

node_version=$(node --version)
node_major=${node_version#v}
node_major=${node_major%%.*}
case "$node_major" in
    ''|*[!0-9]*)
        echo "Could not parse Node.js version '$node_version'." >&2
        exit 1
        ;;
esac
if [ "$node_major" -lt 24 ]; then
    echo "Pandary requires Node.js 24 or newer; found $node_version." >&2
    exit 1
fi

pnpm_version=$(pnpm --version)
pnpm_major=${pnpm_version%%.*}
case "$pnpm_major" in
    11) ;;
    *)
        echo "Pandary requires pnpm 11; found $pnpm_version." >&2
        exit 1
        ;;
esac

# --no-project and --no-python-downloads make this a discovery-only lookup.
python_version=$(uv python find --no-project --no-python-downloads --show-version '>=3.14,<3.15')
case "$python_version" in
    3.14.*) ;;
    *)
        echo "Pandary requires Python >=3.14,<3.15; found $python_version." >&2
        exit 1
        ;;
esac

echo "git:    $(git --version)"
echo "node:   $node_version"
echo "pnpm:   $pnpm_version"
echo "uv:     $(uv --version)"
echo "python: $python_version (discovery-only; no project environment created)"

if [ "$containers" = true ]; then
    require_command docker
    docker_version=$(docker --version)
    compose_version=$(docker compose version)
    echo "docker: $docker_version"
    echo "compose: $compose_version"
fi

if [ "$android" = true ]; then
    if [ -n "${JAVA_HOME:-}" ]; then
        java_command="$JAVA_HOME/bin/java"
        javac_command="$JAVA_HOME/bin/javac"
        if [ ! -x "$java_command" ] || [ ! -x "$javac_command" ]; then
            echo "JAVA_HOME does not contain executable java and javac binaries: $JAVA_HOME" >&2
            exit 1
        fi
    else
        require_command java
        require_command javac
        java_command=$(command -v java)
        javac_command=$(command -v javac)
    fi
    java_version_output=$("$java_command" -version 2>&1)
    java_major=$(printf '%s\n' "$java_version_output" | sed -n 's/.*version "\([0-9][0-9]*\).*/\1/p' | head -n 1)
    if [ "$java_major" != "17" ]; then
        echo "Pandary Android builds require JDK 17; found: $java_version_output" >&2
        echo "Install a JDK 17 and set JAVA_HOME (or put its bin directory on PATH)." >&2
        exit 1
    fi

    android_sdk_root=${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}
    if [ -z "$android_sdk_root" ]; then
        echo "Android SDK was not configured. Set ANDROID_HOME to the SDK directory." >&2
        exit 1
    fi
    if [ -n "${ANDROID_HOME:-}" ] && [ -n "${ANDROID_SDK_ROOT:-}" ] \
        && [ "$ANDROID_HOME" != "$ANDROID_SDK_ROOT" ]; then
        echo "ANDROID_HOME and ANDROID_SDK_ROOT must identify the same SDK directory." >&2
        exit 1
    fi
    require_directory "$android_sdk_root/platforms/android-36" \
        "Android platform 36 is missing. Install it with: sdkmanager 'platforms;android-36'"
    require_directory "$android_sdk_root/build-tools/36.0.0" \
        "Android build-tools 36.0.0 are missing. Install them with: sdkmanager 'build-tools;36.0.0'"
    if [ -x "$android_sdk_root/platform-tools/adb" ]; then
        adb_path="$android_sdk_root/platform-tools/adb"
    elif command -v adb >/dev/null 2>&1; then
        adb_path=$(command -v adb)
    else
        echo "Android Debug Bridge is missing. Install Android SDK Platform-Tools." >&2
        exit 1
    fi

    echo "java:    JDK $java_major ($java_command)"
    echo "android: $android_sdk_root"
    echo "adb:     $adb_path"
fi

echo "Pandary environment check passed."
