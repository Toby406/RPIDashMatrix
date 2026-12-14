#!/usr/bin/env bash
#
# Copy the RPI Dash Matrix Home Assistant integration to a remote HA Core host.
#
# The dashboard itself keeps running on its own machine; this only updates the
# custom_component on the Home Assistant host.
#
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SOURCE="$SCRIPT_DIR/custom_components/rpidashmatrix"

HA_HOST="${HA_HOST:-192.168.1.244}"
HA_USER="${HA_USER:-dietpi}"
HA_CONFIG_DIR="${HA_CONFIG_DIR:-}"
REMOTE="${HA_USER}@${HA_HOST}"

usage() {
    cat <<'EOF'
Copy the RPI Dash Matrix Home Assistant integration to a remote HA Core host.

Usage:
  ./deploy_homeassistant.sh [user@host] [ha_config_dir]

Examples:
  ./deploy_homeassistant.sh
  HA_RESTART=1 ./deploy_homeassistant.sh
  ./deploy_homeassistant.sh root@192.168.1.244 /config
  HA_USER=pi HA_CONFIG_DIR=/home/pi/.homeassistant ./deploy_homeassistant.sh

Defaults:
  HA_HOST = 192.168.1.244
  HA_USER = dietpi
  HA_CONFIG_DIR is auto-detected; on DietPi it is normally
    /mnt/dietpi_userdata/homeassistant

Environment:
  HA_HOST         target host
  HA_USER         SSH user
  HA_CONFIG_DIR   directory containing configuration.yaml
  HA_SUDO         auto (default), 0, or 1. Auto uses sudo when dietpi cannot
                  write to the HA config directory. This is normally needed
                  on DietPi because the files are owned by homeassistant.
  HA_CHOWN=1      direct mode only: chown to homeassistant:homeassistant
                  (sudo mode always does this)
  HA_RESTART=1    restart Home Assistant after copying
  HA_RESTART_CMD  default: sudo systemctl restart home-assistant

Files copied:
  custom_components/rpidashmatrix -> <ha_config_dir>/custom_components/

The integration is transferred with tar over SSH, so it works even when the
remote host has no scp/sftp-server installed.
EOF
}

case "${1:-}" in
    -h|--help)
        usage
        exit 0
        ;;
esac

if [[ -n "${1:-}" ]]; then
    if [[ "$1" == *"@"* ]]; then
        REMOTE="$1"
        HA_HOST="${REMOTE#*@}"
    else
        HA_HOST="$1"
        REMOTE="${HA_USER}@${HA_HOST}"
    fi
fi

if [[ -n "${2:-}" ]]; then
    HA_CONFIG_DIR="$2"
fi

if [[ ! -d "$SOURCE" ]]; then
    echo "error: $SOURCE does not exist (run this from the repository)." >&2
    exit 1
fi

for cmd in ssh tar; do
    if ! command -v "$cmd" >/dev/null 2>&1; then
        echo "error: '$cmd' is not installed locally." >&2
        exit 1
    fi
done

# Reuse one SSH connection for all ssh calls so the password is asked once.
CONTROL_DIR="$(mktemp -d "${TMPDIR:-/tmp}/rpidash-deploy.XXXXXX")"
CONTROL_PATH="$CONTROL_DIR/control"
SSH_OPTS=(
    -o ControlMaster=auto
    -o "ControlPath=$CONTROL_PATH"
    -o ControlPersist=120
)
cleanup() {
    if [[ -S "$CONTROL_PATH" ]]; then
        ssh "${SSH_OPTS[@]}" -O exit "$REMOTE" >/dev/null 2>&1 || true
    fi
    rm -rf "$CONTROL_DIR"
}
trap cleanup EXIT

run_ssh() {
    ssh "${SSH_OPTS[@]}" "$@"
}

run_ssh_tty() {
    ssh "${SSH_OPTS[@]}" -t "$@"
}

echo "Target: $REMOTE"

REMOTE_HOME="$(run_ssh "$REMOTE" 'printf %s "$HOME"')"

if ! run_ssh "$REMOTE" 'command -v tar >/dev/null 2>&1'; then
    echo "error: 'tar' is required on $REMOTE." >&2
    exit 1
fi

if [[ -z "$HA_CONFIG_DIR" ]]; then
    for candidate in \
        "/mnt/dietpi_userdata/homeassistant" \
        "$REMOTE_HOME/.homeassistant" \
        "/home/homeassistant/.homeassistant" \
        "/config" \
        "/srv/homeassistant/.homeassistant"; do
        if run_ssh "$REMOTE" "test -d '$candidate'"; then
            HA_CONFIG_DIR="$candidate"
            break
        fi
    done
fi

if [[ -z "$HA_CONFIG_DIR" ]]; then
    echo "error: could not find the Home Assistant config directory." >&2
    echo "Set HA_CONFIG_DIR=/path/to/config (the directory containing" >&2
    echo "configuration.yaml) and try again." >&2
    exit 1
fi

if ! run_ssh "$REMOTE" "test -f '$HA_CONFIG_DIR/configuration.yaml'"; then
    echo "error: '$HA_CONFIG_DIR/configuration.yaml' was not found on $REMOTE." >&2
    echo "Set HA_CONFIG_DIR to the correct Home Assistant config directory." >&2
    exit 1
fi

COMPONENTS_DIR="$HA_CONFIG_DIR/custom_components"
TARGET="$COMPONENTS_DIR/rpidashmatrix"

# Do not ship local bytecode to the HA host.
rm -rf "$SOURCE/__pycache__"

# Decide whether sudo is needed. On DietPi the config is owned by the
# homeassistant user, so the dietpi user usually cannot write to it.
USE_SUDO="${HA_SUDO:-auto}"
if [[ "$USE_SUDO" == "auto" ]]; then
    if run_ssh "$REMOTE" "test -w '$COMPONENTS_DIR'"; then
        USE_SUDO=0
    elif run_ssh "$REMOTE" "test -w '$HA_CONFIG_DIR'"; then
        USE_SUDO=0
    else
        USE_SUDO=1
    fi
fi

echo "Config: $HA_CONFIG_DIR"

# Stage the component in /tmp as the SSH user, then install it (with sudo if
# needed). This avoids scp/sftp entirely.
STAGE="$(run_ssh "$REMOTE" 'mktemp -d /tmp/rpidashmatrix.XXXXXX')"
echo "Uploading custom_components/rpidashmatrix ..."
tar cf - -C "$(dirname "$SOURCE")" "$(basename "$SOURCE")" \
    | run_ssh "$REMOTE" "tar xf - -C '$STAGE'"

if ! run_ssh "$REMOTE" "test -f '$STAGE/rpidashmatrix/manifest.json'"; then
    echo "error: upload verification failed on $REMOTE." >&2
    exit 1
fi

if [[ "$USE_SUDO" == "1" ]]; then
    echo "Installing with sudo (HA files are owned by homeassistant) ..."
    run_ssh_tty "$REMOTE" "
        sudo mkdir -p '$COMPONENTS_DIR' &&
        sudo rm -rf '$TARGET' &&
        sudo mv '$STAGE/rpidashmatrix' '$TARGET' &&
        sudo chown -R homeassistant:homeassistant '$TARGET' &&
        rm -rf '$STAGE'
    "
else
    echo "Installing ..."
    run_ssh "$REMOTE" "
        mkdir -p '$COMPONENTS_DIR' &&
        rm -rf '$TARGET' &&
        mv '$STAGE/rpidashmatrix' '$TARGET' &&
        rm -rf '$STAGE'
    "

    if [[ "${HA_CHOWN:-0}" == "1" ]]; then
        echo "Setting ownership to homeassistant:homeassistant ..."
        run_ssh_tty "$REMOTE" "sudo chown -R homeassistant:homeassistant '$TARGET'"
    fi
fi

if ! run_ssh "$REMOTE" "test -f '$TARGET/manifest.json'"; then
    echo "error: copy verification failed ($TARGET/manifest.json missing)." >&2
    exit 1
fi

echo "Copied to $REMOTE:$TARGET"

if [[ "${HA_RESTART:-0}" == "1" ]]; then
    echo "Restarting Home Assistant ..."
    run_ssh_tty "$REMOTE" "${HA_RESTART_CMD:-sudo systemctl restart home-assistant}"
    echo "Home Assistant restarted."
else
    echo
    echo "Next steps:"
    echo "  1. Restart Home Assistant Core."
    echo "  2. Settings -> Devices & Services -> Add Integration -> RPI Dash Matrix."
    echo "  3. Use the dashboard IP, port 8081, and the [HTTP] token (if set)."
fi
