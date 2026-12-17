# Tree page and QR card update: how to install

1. On PythonAnywhere, download a copy of `kc_jain_advocate.db` and the `uploads` folder first, as a backup.
2. Upload these files next to the current `app.py`, replacing the old ones:
   `app.py`, `index.html`, `tree-viewer.html`, `photo_labels.json` (new), `ai_photo.py`, `models/`.
3. Press **Reload** on the Web tab.

What happens on first start, one time only:
- Four new optional columns are added to the trees table: English common name, local names, family, references.
  Existing data is not changed.
- `photo_labels.json` adds a photo type (full tree / flower / leaf / fruit / bark) to the existing photos of 36 trees.
  It only adds the type where none is set, so nothing you labelled yourself is overwritten. No photo is moved, renamed or deleted.

Nothing changes in Tree IDs, QR code images or page links, so every printed QR tag keeps opening the same page.

New in the admin "Edit tree" form:
- English name, other local names, family, references and photo credits
- Each photo gets a type, a caption and a credit, and can be moved up or down or removed
- A formatting bar for the description (headings, bold, lists, table, emojis)
- "Preview page" shows the unsaved page before you save
- "Preview & download QR card" (also the "QR card" button on each row in Trees & QR)
- A Tree ID that is already used by another tree is refused
