[← Index](README.md)

# Files

Everything goes to `storage` in the current folder, unless `--storage` or
`KOBO_COURIER_STORAGE_DIR` says otherwise. **Decrypted submissions are saved there
in plain text.** The folder ignores itself in Git.

```
storage/<server>/<project uid>/
├── submissions/<root uuid>/       submission.xml and its attachments
├── decrypted/<root uuid>/         the same, once decrypted
├── supplements/<root uuid>.json   its transcripts, translations and analysis
├── reports/<date>-<operation>.txt, and the errors of a transfer in a `.csv`
├── project/
│   ├── project.json
│   ├── versions/<uid>.json        each deployed version of the form
│   ├── form_media/                files that the form uses
│   └── map_layers/                layers added to the map
└── .courier/                      hidden: what was downloaded and uploaded
```

The accounts, the registered keys and the settings of the servers are in the folder
of the application, with the keys that it creates, see
[Encrypting a project](encryption.md). The API tokens and the passphrases are never in a
file: they are in the keyring of the system if you choose to save them. Otherwise the
window keeps them until it is closed, and each command asks for what it needs.

The folder of a submission holds nothing but `submission.xml` and its attachments,
like in the ZIP file that Enketo exports.

---

← Previous: [How the data is protected](protection.md) | [Index](README.md) | Next: [Connections and server errors](connections.md) →
