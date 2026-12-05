# Home Mind Slicer

Slices models for Home Mind's House > 3D Print tab, with OrcaSlicer and the printer maker's own profiles, and opens
OrcaSlicer's full window in Home Assistant when you want every setting.

Install it, start it, and leave it running. Home Mind finds it on Home Assistant's internal network by itself; no port
needs to be opened.

## The full window

Open the app's page (or turn on **Show in sidebar** and use **Slicer**), or press **Open the full slicer** in Home
Mind's 3D Print tab. It is OrcaSlicer itself: pick the printer, paint colours, assign filaments to parts, and change
any setting. It starts with the Flashforge Creator 5 Pro and its nozzles and filaments already chosen. Its Home page
and setup wizard are web pages that stay blank here; everything for slicing is on Prepare and Preview.

Files go through the shared folder `/share/slicer`:

- `models/`: models to open. **Open in the full slicer** in Home Mind's tab saves the model here, and the window's
  file dialog has it as a bookmark (Models).
- `prints/`: export the sliced G-code here (File > Export > Export G-code, bookmark Prints). Home Mind's tab lists
  these files with a **Send to printer** button, which uploads without starting.

It draws with the processor (no graphics card), so turning the 3D view is slower than on a computer. It keeps about a
gigabyte of memory while it's on; turn `full_window` off if you only slice from Home Mind's tab.

## Home Mind's Plate page

Home Mind's 3D Print tab has a **Plate** page laid out for a phone (Home Mind 0.68 and this app 0.3 or later). It lays
out models on the printer's bed and sends them here to slice exactly where they sit. Models it opens from the Models
folder come from `/share/slicer/models`.

## The picture on the printer's screen

Each slice draws a picture of the plate on a small virtual screen of its own (apart from the full window) and writes
it into the G-code's header at the size the printer's profile asks for (140 × 110 on the Creator 5), so the printer
shows the print instead of a plain file icon (this app 0.5 or later). The same picture shows in Home Mind, on the
slice and on 3D Print's printer card while the file prints (`/picture?name=<file>.gcode`).

## Options

| Option | Default | What it does |
|---|---|---|
| `keep_hours` | 48 | how long sliced files stay before they're tidied away |
| `max_minutes` | 20 | a slice that runs longer than this is stopped |
| `full_window` | true | runs OrcaSlicer's own window for the app's page |

amd64 only, because OrcaSlicer's Linux build is.
