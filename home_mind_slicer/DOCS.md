# Home Mind Slicer

Slices models for Home Mind's House > 3D Print tab, with OrcaSlicer and the printer maker's own profiles.

Install it, start it, and leave it running. Home Mind finds it on Home Assistant's internal network by itself; no port
needs to be opened. It uses CPU only while a slice runs.

## Options

| Option | Default | What it does |
|---|---|---|
| `keep_hours` | 48 | how long sliced files stay before they're tidied away |
| `max_minutes` | 20 | a slice that runs longer than this is stopped |

amd64 only, because OrcaSlicer's Linux build is.
