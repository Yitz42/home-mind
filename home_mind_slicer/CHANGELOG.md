# Changelog

## 0.2.0
- OrcaSlicer's full window on the app's page in Home Assistant (noVNC, only through Home Assistant's ingress), with
  option `full_window` to turn it off.
- A shared folder, `/share/slicer`, with `models/` to open in the window and `prints/` for exported G-code, which
  Home Mind's 3D Print tab can send to the printer.

## 0.1.0
- First version: OrcaSlicer 2.5.3 with its own printer profiles (Flashforge Creator 5 Pro and others), sliced on this
  box for Home Mind's 3D Print tab. One slice at a time; sliced files are kept for `keep_hours`.
