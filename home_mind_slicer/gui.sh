#!/bin/sh
# The full OrcaSlicer window, for the app's page in Home Assistant: a virtual screen (Xvfb) with a window manager,
# a VNC server on that screen (local only, no password) and websockify serving noVNC and the VNC socket on port 6080,
# which only Home Assistant's ingress reaches (ingress_only.py turns away connections that didn't come through it).
# The screen can change size (screen.py): 1920x1080 for a computer, or the phone's shape for the phone layout.
# OrcaSlicer draws with software OpenGL (llvmpipe), so it works without a graphics card, but it is slower than a desktop.
export DISPLAY=:1
GUI_HOME=/data/gui-home
FILES=${FILES_DIR:-/share/slicer}
mkdir -p "$GUI_HOME/.config/gtk-3.0" "$FILES/models" "$FILES/prints"
# the file dialogs start with the shared folder's models and prints
printf 'file://%s/models Models\nfile://%s/prints Prints\n' "$FILES" "$FILES" > "$GUI_HOME/.config/gtk-3.0/bookmarks"

# the frame is the largest size allowed; RandR picks the size in use
Xvfb :1 -screen 0 2560x2560x24 +extension GLX +render -nolisten tcp -noreset > /tmp/xvfb.log 2>&1 &
for i in $(seq 1 100); do xdpyinfo > /dev/null 2>&1 && break; sleep 0.2; done
python3 /gui/screen.py 1920 1080
HOME="$GUI_HOME" openbox --config-file /gui/openbox.xml > /tmp/openbox.log 2>&1 &
# x11vnc is started again whenever it stops: screen.py stops it after a size change, since it can't follow one
( while true; do
    x11vnc -display :1 -localhost -rfbport 5900 -forever -shared -nopw -noxdamage -quiet >> /tmp/x11vnc.log 2>&1
    sleep 0.3
  done ) &
python3 /gui/serve.py > /tmp/websockify.log 2>&1 &

BIN=$(cat /opt/orca/BIN)
LIBS=$(cat /opt/orca/LIBS)
RUN=""
command -v dbus-run-session > /dev/null 2>&1 && RUN="dbus-run-session --"
echo "Home Mind Slicer: full window on display :1, open it from the app's page in Home Assistant"
while true; do
    # shellcheck disable=SC2086
    HOME="$GUI_HOME" LD_LIBRARY_PATH="$LIBS" LIBGL_ALWAYS_SOFTWARE=1 GALLIUM_DRIVER=llvmpipe \
        WEBKIT_DISABLE_COMPOSITING_MODE=1 WEBKIT_DISABLE_DMABUF_RENDERER=1 NO_AT_BRIDGE=1 \
        SSL_CERT_FILE=/etc/ssl/certs/ca-certificates.crt \
        $RUN "$BIN" > /tmp/orca-gui.log 2>&1
    echo "Home Mind Slicer: the OrcaSlicer window closed (code $?); opening it again"
    tail -n 20 /tmp/orca-gui.log
    sleep 5
done
