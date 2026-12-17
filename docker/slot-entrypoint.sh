#!/bin/sh
# Pure-graphics dumb sandbox entrypoint: zero API keys, zero DB mounts, `--network=none`.
# Exposes X11 socket at /tmp/.X11-unix/X${SKY_DISPLAY_NUM} so the host brain drives frames & XTEST directly.
set -eu

WIDTH="${SKY_WIDTH:-1366}"
HEIGHT="${SKY_HEIGHT:-768}"
DISPLAY_NUM="${SKY_DISPLAY_NUM:-99}"
export DISPLAY=":${DISPLAY_NUM}"
export HOME="${HOME:-/tmp/skyhome}"

rm -f "/tmp/.X${DISPLAY_NUM}-lock" "/tmp/.X11-unix/X${DISPLAY_NUM}" 2>/dev/null || true
mkdir -p "${HOME}/.cache" "${HOME}/.mozilla/firefox" "${HOME}/.camoucat" \
         /tmp/.X11-unix /workspace/browser_data /workspace/media 2>/dev/null || true
chmod 0700 "${HOME}" 2>/dev/null || true
chmod 1777 /tmp/.X11-unix 2>/dev/null || true

Xvfb "${DISPLAY}" -screen 0 "${WIDTH}x${HEIGHT}x24" -nolisten tcp -ac &
XVFB_PID=$!

# Wait up to 3s for X11 Unix domain socket
i=0
while [ ! -S "/tmp/.X11-unix/X${DISPLAY_NUM}" ] && [ "$i" -lt 100 ]; do
  i=$((i + 1))
  sleep 0.03
done

# Minimal window manager (~4MB RAM) so native file-upload dialogs & popups focus cleanly
openbox --sm-disable >/dev/null 2>&1 &

# Local loopback TCP -> Unix-socket proxy forwarder (connects dynamically per request, works for warm standby slots!)
if command -v socat >/dev/null 2>&1; then
  socat TCP-LISTEN:31280,bind=127.0.0.1,reuseaddr,fork UNIX-CONNECT:/run/sky-proxy/proxy.sock >/dev/null 2>&1 &
fi

if [ "${1:-}" = "standby" ]; then
  # Warm standby slot (~22MB RAM, 0% CPU) waiting for `docker exec` browser attachment
  wait "$XVFB_PID"
  exit 0
fi

exec "$@"
