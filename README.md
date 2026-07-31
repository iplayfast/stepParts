# stepParts

A FreeCAD addon that searches the [step.parts](https://step.parts) online catalog
of open STEP CAD parts and inserts results directly into the active document.

> **Where to find it:** after installing, look under **Accessories → Search
> step.parts...** in the menu bar. It's a single menu entry, not a separate
> workbench, so there's nothing to switch into from the workbench dropdown.

## How it works

There is no API server to depend on. The catalog (`catalog/parts.json`) and
every STEP file live in the [earthtojake/step.parts](https://github.com/earthtojake/step.parts)
repo — the STEP files via Git LFS. The addon downloads `parts.json` once
(cached locally, refreshed via an ETag check so new parts appear
automatically), searches it in-memory, and pulls STEP files straight from raw
GitHub. It keeps working as long as GitHub is up.

Result thumbnails are reconstructed on the fly: a preview is named
`<id>-<sha256>.png`, and that sha256 is the STEP file's Git LFS object id, so
the addon reads the small LFS pointer from GitHub to build the thumbnail URL.
Those images are still served from the step.parts host — if it goes offline,
thumbnails stop loading but search and insert keep working.

## Install

Clone into your FreeCAD `Mod` directory:

```bash
git clone https://github.com/iplayfast/stepParts.git \
  ~/.local/share/FreeCAD/Mod/stepParts
```

Restart FreeCAD. The entry appears under **Accessories → Search step.parts...**.

## License

LGPL-2.1-or-later. See [LICENSE](LICENSE).
