# OrcaSlicer's own Linux build (its "Ubuntu 24.04" AppImage, extracted) driven from the command line, with a small
# standard-library service in front. The command-line path never opens a window. The full window (option full_window)
# runs on a virtual screen and reaches the browser through noVNC on the app's page in Home Assistant (gui.sh).
# Debian 13 rather than Ubuntu 24.04: the AppImage links FFmpeg 7 (libavcodec 61), which Ubuntu 24.04 doesn't ship.
FROM debian:trixie-slim
ARG ORCA_VERSION=2.5.3
ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1 HOME=/data/home LANG=C.UTF-8
RUN apt-get update && apt-get install -y --no-install-recommends \
        python3 ca-certificates curl file binutils git \
        libgtk-3-0t64 libwebkit2gtk-4.1-0 libgl1 libegl1 libglu1-mesa libosmesa6 libopengl0 \
        libgstreamer1.0-0 libgstreamer-plugins-base1.0-0 libsecret-1-0 libnotify4 libsm6 libxkbcommon0 \
        libavcodec61 libavformat61 libavutil59 libswscale8 libmspack0t64 \
        fonts-dejavu-core locales \
        xvfb x11vnc x11-utils x11-xserver-utils openbox novnc websockify libgl1-mesa-dri dbus \
    && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL -o /tmp/orca.AppImage \
        "https://github.com/OrcaSlicer/OrcaSlicer/releases/download/v${ORCA_VERSION}/OrcaSlicer_Linux_AppImage_Ubuntu2404_V${ORCA_VERSION}.AppImage" \
    && sha256sum /tmp/orca.AppImage \
    && chmod +x /tmp/orca.AppImage && cd /opt && /tmp/orca.AppImage --appimage-extract > /dev/null \
    && mv /opt/squashfs-root /opt/orca && rm /tmp/orca.AppImage \
    && echo "${ORCA_VERSION}" > /opt/orca/VERSION
COPY slicer.py /slicer.py
COPY check_libs.sh /check_libs.sh
COPY gui.sh /gui.sh
COPY gui /gui
# noVNC's pages, with an index that finds the VNC socket under Home Assistant's ingress path and picks the phone
# layout on a phone
RUN cp -rL /usr/share/novnc /opt/novnc-web && cp /gui/index.html /gui/phone.html /opt/novnc-web/ \
    && test -f /opt/novnc-web/vnc.html && test -f /opt/novnc-web/core/rfb.js && test -f /opt/novnc-web/core/input/keysymdef.js
# The release packs its printer profiles into .opc files; take the same tag's profile JSON (only the .json files) from
# OrcaSlicer's own repository, to list them and to hand them to the command line.
RUN git clone -q --depth 1 --branch "v${ORCA_VERSION}" --filter=blob:none --no-checkout \
        https://github.com/OrcaSlicer/OrcaSlicer.git /tmp/orca-src \
    && cd /tmp/orca-src && git sparse-checkout set --no-cone '/resources/profiles/**/*.json' \
    && git checkout -q && mv resources/profiles /opt/orca-profiles && cd / && rm -rf /tmp/orca-src
RUN sh /check_libs.sh && python3 /slicer.py --count
CMD ["python3", "/slicer.py"]
