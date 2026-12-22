[← Index](README.md)

# Installation

Python 3.12 or later is required. `pip` does not create the virtual environment, so
create it first:

```shell
python3 -m venv .venv      # on Windows: python -m venv .venv
source .venv/bin/activate  # on Windows: .venv\Scripts\activate
pip install -e ".[dev,ui]"
```

If `python3` is an older version, name the one to use, e.g. `python3.12 -m venv .venv`.
Activate the environment again in each new terminal: the `kobo-courier` command is only
available there.

`ui` is only needed for the window. Its page has to be compiled, with Node 22 or later:

```shell
cd frontend
npm install
npm run build
```

To work on the page, see [Development](development.md).

## Add your account

`kobo-courier ui` opens the window, which asks for your account. It shares its accounts,
its keys and its [files](files.md) with the commands:

```shell
# The API token is in KoboToolbox, under Account settings > Security. It is asked
# for, and you choose whether this computer remembers it. `my-account` is an alias:
# what to call this account here
kobo-courier accounts add my-account --server eu
kobo-courier accounts add my-server --kpi-url https://kf.example.org --openrosa-url https://kc.example.org

# Switch to an account. `accounts list` shows the current one with a star, and
# `--account` chooses another one for a single command
kobo-courier accounts use my-account

kobo-courier projects   # with the commands that your account can use on each of them
```

`kobo-courier help` explains where to start with the commands, and `kobo-courier help
decrypt` gives the options of a command.

## Token and passphrases

When you add an account, you choose whether this computer remembers its API token. It is
then kept in the keyring of the system, i.e. its password manager: Credential Manager on
Windows, Keychain on macOS, Secret Service on Linux.

For an automated task, it can also be in an environment variable. Its name is
`KOBO_COURIER_TOKEN_`, then the alias of the account in capitals, with `_` instead of
dashes and dots:

```shell
# For the account `my-account`
export KOBO_COURIER_TOKEN_MY_ACCOUNT=<API token>
```

> [!NOTE]
> **Windows:** in PowerShell, `$env:KOBO_COURIER_TOKEN_MY_ACCOUNT = '<API token>'`.

Otherwise, each command asks for the token, and the window asks once each time it is
opened.

The [passphrase](encryption.md) of a private key can be saved in the keyring too, but not
in an environment variable. Otherwise, it is asked for in the same way.

---

[Index](README.md) | Next: [Encrypting a project](encryption.md) →
