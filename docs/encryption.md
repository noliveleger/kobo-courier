[← Index](README.md)

# Encrypted projects

```shell
# From an XLSForm, which creates the project on the current account...
kobo-courier encrypt path/to/MyForm.xlsx

# ... or from an existing project, as long as it has no submissions and is not archived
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
where they are. The window can also delete the files of a key that it forgets, if you ask
for it: without another copy, the data encrypted with that key is lost.

A name of key has no spaces, e.g. `survey-2026`. New keys are 3072-bit RSA keys;
2048-bit keys, like those that the documentation of ODK shows, are still accepted.

When the form of a project gets another key, or loses its encryption, the application
warns, and refuses to upload anything to it: see
[How the data is protected](protection.md#when-the-key-of-a-project-changes).
`kobo-courier keys remove <name> --project <project uid>` tells it that the project
does not use that key anymore, without changing anything on the server.

A private key can have a passphrase. It is optional, but without one, whoever gets
the file can read the data. `keys create` asks for it (Enter for none), and the
application offers to save it in the keyring of the system (Credential Manager on
Windows, Keychain on macOS, Secret Service on Linux), so that it is only typed once.
Otherwise the window keeps it until it is closed, and each command asks for it.
`keys remove` deletes it from there. To add a passphrase to a key that has none, with
OpenSSL 3 or later (`openssl version` tells which one you have):

```shell
openssl pkcs8 -topk8 -scrypt -scrypt_N 16384 -scrypt_r 8 -scrypt_p 5 -in path/to/MyPrivateKey.pem -out path/to/MyProtectedKey.pem
kobo-courier keys add path/to/MyProtectedKey.pem --name <the same name>
```

> [!NOTE]
> **macOS:** the `openssl` command that comes with the system is LibreSSL, which
> cannot do it. Install OpenSSL 3, e.g. with Homebrew, and use its `openssl`.

Delete the first file only once the second one works. **Whoever loses the private key loses the data.**

## Submissions encrypted by Enketo

Two bugs of Enketo are worked around:

- Before kobotoolbox/enketo#1629 (November 2026), some files of submissions with
  attachments were encrypted in a way that ODK Briefcase cannot decrypt. They are
  repaired.
- Before kobotoolbox/enketo#1422 (August 2025), the signature of submissions with
  accents was computed in another way. It is recognized.

---

← Previous: [Downloading submissions](download.md) | [Index](README.md) | Next: [How the data is protected](protection.md) →
