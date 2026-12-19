# kobo-courier

Download, decrypt and transfer the submissions of KoboToolbox projects, from a window or
from the command line.

[ODK Briefcase](https://github.com/getodk/briefcase) was the usual way to get encrypted
submissions out of a server and to decrypt them. It has been deprecated since 2022.
kobo-courier is an open source replacement, made for KoboToolbox.

Since it already downloads submissions and knows how to upload them, it also does the
work of two other tools. One application covers it all:

- **Encrypted data, instead of ODK Briefcase.** Create the keys, encrypt a project,
  download its submissions with their files, and decrypt them. It does not export to CSV:
  the decrypted submissions are XML files, next to their attachments.
- **Transfers, like [kobo-transfer](https://github.com/kobotoolbox/kobo-transfer).** Copy
  a project and its submissions to another account or another server, encrypted or not,
  with the versions of its form, its validation statuses, its transcripts, its
  translations and its qualitative analysis. A transfer that was interrupted carries on
  where it stopped. It also uploads the ZIP files that Enketo exports from a browser.
- **Dummy submissions, like [mockobo](https://github.com/kobotoolbox/mockobo).** For
  developers, to test a form. This is not available yet.

Submissions are decrypted on your computer, and the private key never leaves it.
Encrypted data is only uploaded encrypted, unless you ask otherwise.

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
kobo-courier projects
kobo-courier download <project uid>
kobo-courier upload <project uid> --to-account <other account>
```

`kobo-courier help` explains the rest.

## Documentation

- [Installation](docs/installation.md)
- [Downloading submissions](docs/download.md): accounts, private keys, updates
- [Encrypted projects](docs/encryption.md): create the keys, encrypt a project, passphrases
- [How the data is protected](docs/protection.md): what is encrypted, what is not, and
  the limits of KoboCollect and Enketo
- [Uploading submissions](docs/transfer.md): to another project, account or server, or
  from a ZIP file of Enketo. What is kept and what is lost
- [Connections and server errors](docs/connections.md): how fast it goes, why it stops
- [Files](docs/files.md): what is saved on your computer, and where
- [Development](docs/development.md)

## Written with AI

Built by [Olivier Léger](https://github.com/noliveleger) with
[Claude Code](https://claude.com/claude-code) (Claude Opus). The back end was reviewed by a
human, the front end was not: reviews are welcome.

## Status

| Feature                                                                                 | State |
|-----------------------------------------------------------------------------------------|---|
| Download and decrypt (command line)                                                     | Done |
| Create keys and encrypt a project (command line)                                        | Done |
| Upload a ZIP file from Enketo, or a project to another account or server (command line) | Done |
| Transcripts, translations and qualitative analysis of the submissions                   | Done |
| Validation statuses of the submissions that are uploaded                                | Done |
| GUI: accounts, download, decrypt, upload, keys, encrypt a project                       | Done |
| Developer mode: send dummy submissions to test a form, like mockobo                     | To do |

## License

kobo-courier follows the license of [KPI](https://github.com/kobotoolbox/kpi):
[AGPL-3.0](LICENSE). Some files of the tests come from other projects and keep their own
license, Apache 2.0, see [tests/fixtures](tests/fixtures/README.md).
