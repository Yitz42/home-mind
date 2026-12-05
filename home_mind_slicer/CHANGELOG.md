# Changelog

## 0.5.0
- **A picture of the print on the printer's screen:** OrcaSlicer's command line only draws the plate's picture with a
  screen to draw on, so slices had none and the Creator 5 showed a plain file icon. Each slice now runs on a small
  virtual screen of its own, and the picture is written into the G-code's header at the size the printer's profile
  asks for (140 × 110 on the Creator 5), in the usual `; thumbnail begin` form. `/job/<id>/thumb.png` now gives the
  full-size picture.
- `/picture?name=<file>.gcode` gives the picture of the newest slice whose G-code has that name, so Home Mind's
  printer card can show the print that is running, also after a restart.
- The slice's 3MF copy (`--export-3mf`) is written again: it was given a full path, which OrcaSlicer puts under the
  output folder a second time, so it was never saved.

## 0.4.1
- `/slice` takes `colours=RRGGBB,…`, one per filament, and gives them to OrcaSlicer. Without them OrcaSlicer turns
  the prime tower off whenever every filament is the same preset, even when each head holds a different colour. Two
  heads with the same colour are told apart by one step of blue so the tower stays.

## 0.4.0
- `/slice` takes `set=key:value,…` for the Plate page's extra settings (layer height, walls, top and bottom layers,
  infill pattern, support style, brim, seam, prime tower). Only those keys and sensible values are accepted;
  anything else is refused. `/profiles` lists each process preset's own values for them.

## 0.3.0
- For Home Mind's phone Plate page (Home Mind 0.68): each printer profile now says its bed size and height, and
  `GET /files/model/<name>` hands a model from the Models folder back to the page.

## 0.2.0
- OrcaSlicer's full window on the app's page in Home Assistant (noVNC, only through Home Assistant's ingress), with
  option `full_window` to turn it off. It starts on Prepare with the Creator 5 Pro and its filaments chosen.
- A shared folder, `/share/slicer`, with `models/` to open in the window and `prints/` for exported G-code, which
  Home Mind's 3D Print tab can send to the printer.
- 3MF files slice: 0.1.0 passed OrcaSlicer a stray value after `--allow-newer-file`, so every 3MF stopped with "input
  files not found".

## 0.1.0
- First version: OrcaSlicer 2.5.3 with its own printer profiles (Flashforge Creator 5 Pro and others), sliced on this
  box for Home Mind's 3D Print tab. One slice at a time; sliced files are kept for `keep_hours`.
