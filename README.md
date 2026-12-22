# kobo-courier

Encrypt your KoboToolbox projects, and decrypt their submissions on your own computer,
from a window or from the command line.

In an encrypted project, each submission is encrypted on the phone or in the browser that
collects it. KoboToolbox stores it without being able to read it: only your private key
can, and it never leaves your computer.

- **Encrypt.** Create the keys, then encrypt a project from an XLSForm, or an existing one
  that has no submissions yet.
- **Decrypt.** Get the new submissions with their attachments, and decrypt them. Only what
  is new is downloaded.
- **Stay safe.** The signature of each submission is checked, and you are warned if
  somebody changes the key of a project or removes its encryption.

It is an open source replacement for
[ODK Briefcase](https://github.com/getodk/briefcase), deprecated since 2022, made for
KoboToolbox. It does not export to CSV: the decrypted submissions are XML files, next to
their attachments.

It can also [copy a project](docs/copy.md) to another account or server, encrypted or not.

> [!WARNING]
> **This is not an official KoboToolbox product.** It is neither endorsed nor supported by
> KoboToolbox: please do not contact its support team about this application, open an
> issue in this repository instead.
>
> **This is alpha software.** It may contain bugs, lose or duplicate data, and change
> without notice from one version to the next. Try it on a test project first, keep a
> backup of your data and of your private keys, and check the result before you delete
> anything from the original project.
>
> It is provided "as is", without warranty of any kind. **Use it at your own risk.**

## Quick start

Python 3.12 or later is required, and Node 22 or later to compile the page of the window:

```shell
python3 -m venv .venv      # on Windows: python -m venv .venv
source .venv/bin/activate  # on Windows: .venv\Scripts\activate
pip install -e ".[ui]"
npm --prefix frontend install
npm --prefix frontend run build
kobo-courier ui
```

Or with the commands only, which need neither `ui` nor Node:

```shell
kobo-courier accounts add my-account --server eu   # it asks for your API token
kobo-courier encrypt path/to/MyForm.xlsx           # it can create the keys
kobo-courier decrypt <project uid>                 # each time you want what is new
```

`kobo-courier help` explains the rest.

## Documentation

- [Installation](docs/installation.md), and how to add your account
- [Encrypting a project](docs/encryption.md): keys, passphrases
- [Decrypting submissions](docs/decrypt.md): private keys, updates, projects that are not
  encrypted
- [How the data is protected](docs/protection.md): what is encrypted, what is not, and
  the limits of KoboCollect and Enketo
- [Files](docs/files.md): what is saved on your computer, and where
- [Connections and server errors](docs/connections.md): how fast it goes, why it stops
- [Copying a project](docs/copy.md): to another account or server, or from a ZIP file
  of Enketo. What is kept and what is lost
- [Development](docs/development.md)

## Written with AI

Built by [Olivier Léger](https://github.com/noliveleger) with
[Claude Code](https://claude.com/claude-code) (Claude Opus). The back end was reviewed by a
human, the front end was not: reviews are welcome.

## License

kobo-courier follows the license of [KPI](https://github.com/kobotoolbox/kpi):
[AGPL-3.0](LICENSE). Some files of the tests come from other projects and keep their own
license, Apache 2.0, see [tests/fixtures](tests/fixtures/README.md).
