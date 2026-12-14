[← Index](README.md)

# Encrypted projects

```shell
# From an XLSForm, which creates the project on the current account...
kobo-courier encrypt path/to/MyForm.xlsx

# ... or from an existing project, as long as it has no submissions
kobo-courier encrypt <project uid>
```

The command asks which keys to use, unless `--key`, `--public-key`,
`--private-key` or `--new-key` tell it, then deploys the project. The XLSForm is not
changed: what is encrypted is the data. A form that already has a public key keeps
it. `kobo-courier keys create <name>` only creates the keys.

The keys that the application creates go to its folder, unless you choose another
place, e.g. an encrypted USB drive with `--path`:

- macOS: `~/Library/Application Support/kobo-courier/keys`
- Windows: `%LOCALAPPDATA%\kobo-courier\keys`
- Linux: `~/.config/kobo-courier/keys`

`KOBO_COURIER_CONFIG_DIR` changes this folder. **Keep a copy of each private key
somewhere else**: if this folder is lost, so is the data.

Each project can have its own key. The form holds the public one, which tells the
application which private key to use, and `kobo-courier keys list` shows the projects
of each key. Private keys are never sent, nor copied: the application only remembers
where they are.

A private key can have a passphrase. It is optional, but without one, whoever gets
the file can read the data. `keys create` asks for it (Enter for none), and the
application offers to save it in the keyring of the system (Keychain, on macOS), so
that it is only typed once. `keys remove` deletes it from there. To add a passphrase
to a key that has none:

```shell
openssl pkcs8 -topk8 -v2 aes256 -in path/to/MyPrivateKey.pem -out path/to/MyProtectedKey.pem
kobo-courier keys add path/to/MyProtectedKey.pem
```

Delete the first file only once the second one works. **Whoever loses the private key loses the data.**

## Submissions encrypted by Enketo

Two bugs of Enketo are worked around:

- Before kobotoolbox/enketo#1629 (November 2026), some files of submissions with
  attachments were encrypted in a way that ODK Briefcase cannot decrypt. They are
  repaired.
- Before kobotoolbox/enketo#1422 (August 2025), the signature of submissions with
  accents was computed in another way. It is recognized.

---

← Previous: [Downloading submissions](download.md) | [Index](README.md) | Next: [Sending submissions](transfer.md) →
