[← Index](README.md)

# Copying a project

```shell
# To another account or server: a new project is created there, with its files and
# every version of its form
kobo-courier copy <project uid> --to-account my-server

# ... or to a project that already exists there
kobo-courier copy <project uid> --target-asset-uid <other project uid> --to-account my-server

# From a ZIP file exported by Enketo, or from the folder it was extracted to
kobo-courier upload path/to/MyForm.zip
```

In the window, choose "All projects" in the menu next to the search field. "Copy to…"
and "Upload a ZIP file…" are in the "…" menu of each project.

To get a project on this computer only, see [Decrypting submissions](decrypt.md): `decrypt`
if it is encrypted, `download` otherwise.

What the other project already has is left out. To carry on after an interruption, or to
update a copy, give its UID to `--target-asset-uid`: without it, each `copy` to an
account creates another project. What was uploaded is remembered in the storage folder.
From another computer, or after another tool such as kobo-transfer, the project is read
instead: the submissions it already has are recognized, and only what it lacks is
uploaded. The report lists everything that did not go well. The errors are also in a CSV
file, with the `rootUuid` of each submission.

- **Copy on this computer.** The data always goes through your computer, where a copy
  stays. It is updated first, and nothing is uploaded if something is missing.
  `--no-update` uploads what is already on this computer, e.g. if the original server
  does not exist anymore.
- **Versions.** Each submission is uploaded with the version of the form that it was
  collected with. In an existing project, versions are recognized by their questions
  and choices. A submission is refused if the project does not have its version. If it does
  not say which one it is, it gets the current version: the files of the questions that
  this version does not have are lost. The report lists these submissions and files.
- **Submissions edited since they were uploaded.** `copy` again to the same project: the
  new data replaces the previous one there, as an edit, without the files that it
  already has. If somebody edited the submission in that project too, nothing is
  uploaded, theirs is kept and the report says so. Your account needs the right to edit
  its submissions. The submissions of an encrypted project cannot be edited.
- **Submissions edited before they are uploaded.** Their history cannot be uploaded.
  They arrive as new ones, with their original UUID. If the form changed between the
  collection and the last edit, the server only remembers the version they were
  collected with. It deletes the files of the questions that are neither in that version
  nor in the current one. Versions and submissions are uploaded in the order that saves
  as many files as possible, and the report lists what may be wrong.
- **Drafts.** Those of an Enketo file are left out: finalize them first, or use
  `--drafts` to upload them as they are, e.g. to save what a broken device holds. They
  may be incomplete, and hold data of hidden questions. Beware, Enketo never
  encrypts them in the file, even if the project is encrypted.
- **Encrypted projects.** Everything is encrypted on your computer before it is
  uploaded, with the key of the project that receives it. Submissions that are already
  encrypted are decrypted first, which needs their private key. `--decrypted` is needed
  to upload them to a project that is not encrypted.
- **Validation statuses** are always uploaded, including for the submissions that the
  project already had. You can `copy` again later: only the ones that changed since are
  uploaded. If somebody changed the status of a submission in the other project, theirs
  is kept, and the report says so. The date and the author of each status are lost. Your
  account needs the right to validate the submissions of the other project, and to see
  them.
- **Transcripts, translations and qualitative analysis** are left out, unless you add
  `--supplements`: it makes the copy slower. The window only offers it if the project
  can have some.
  - They all become **manual** in the other project, because KoboToolbox does not accept
    automatic ones from outside. Nothing shows anymore that a transcript was automatic,
    or that a response was generated with AI.
  - Automatic transcripts and translations that nobody accepted yet are left out. The
    report counts them.
  - If the other project does not have a language or an analysis question, it is added.
  - You can `copy` again later: only what changed since is uploaded. If somebody
    changed the same transcript in the other project, theirs is kept, and the report
    says so.
  - Their history, their dates and their authors are lost.
  - Your account needs the right to edit the submissions of the other project. Encrypted
    projects cannot receive any of this.
- **Files of the form and layers of the map** are copied to a new project, but not to one
  that already exists.
- **Dates** are kept. The submissions belong to the account that uploads them.

---

← Previous: [Connections and server errors](connections.md) | [Index](README.md) | Next: [Development](development.md) →
