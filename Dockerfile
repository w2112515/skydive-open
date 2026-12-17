# skydive-open pure-graphics dumb sandbox slot:
#   - PID 1 `tini` reaps all Chromium/SwiftShader grandchild processes
#   - `Xvfb` + `openbox` renders native file-chooser dialogs cleanly for video uploads
#   - `xclip` + `socat` bridges clipboard UTF-8 & `--network=none` Unix-socket proxy
#   - Managed policy `lockdown.json` blocks DevTools, `file://*`, and `chrome://*` escapes
#   - ZERO platform secrets (`DEEPSEEK_API_KEY`) or multi-tenant DBs inside the container!
FROM debian:bookworm-slim

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      tini \
      xvfb \
      openbox \
      chromium \
      xclip \
      socat \
      ca-certificates \
      fonts-noto-cjk \
      fonts-noto-color-emoji \
      fonts-dejavu-core \
 && rm -rf /var/lib/apt/lists/* \
 && mkdir -p /etc/chromium/policies/managed /etc/xdg/openbox /workspace/browser_data /workspace/media /run/sky-proxy /tmp/.X11-unix \
 && useradd -m -u 10001 skyuser \
 && chown -R skyuser:skyuser /workspace /run/sky-proxy \
 && chmod 1777 /workspace /tmp/.X11-unix

COPY docker/chromium-lockdown.json /etc/chromium/policies/managed/lockdown.json
COPY docker/openbox-rc.xml /etc/xdg/openbox/rc.xml
COPY docker/slot-entrypoint.sh /usr/local/bin/slot-entrypoint.sh
RUN chmod 0644 /etc/chromium/policies/managed/lockdown.json /etc/xdg/openbox/rc.xml \
 && chmod 0755 /usr/local/bin/slot-entrypoint.sh

USER skyuser
WORKDIR /workspace

ENTRYPOINT ["/usr/bin/tini", "--", "/usr/local/bin/slot-entrypoint.sh"]
CMD ["standby"]
