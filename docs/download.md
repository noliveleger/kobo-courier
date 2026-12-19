[← Index](README.md)

# Downloading submissions

`kobo-courier help` explains where to start with the commands, and `kobo-courier help
download` gives the options of a command. `kobo-courier ui` opens the same application
in a window: it shares its accounts, its keys and its [files](files.md) with the
commands.

```shell
# The API token is in KoboToolbox, under Account settings > Security. It is asked
# for, and you choose whether to save it in the keyring of the system
kobo-courier accounts add my-account --server eu
kobo-courier accounts add my-server --kpi-url https://kf.example.org --kc-url https://kc.example.org

# Switch to an account. `accounts list` shows the current one with a star, and
# `--account` chooses another one for a single command
kobo-courier accounts use my-account

kobo-courier projects   # with what your account is allowed to do with each of them

# Only for encrypted projects, `download` needs it. The key stays where it is
kobo-courier keys add path/to/MyPrivateKey.pem --project <project uid>

kobo-courier download <project uid>
# For an encrypted project. `kobo-courier decrypt <project uid>` also does it later,
# without downloading anything
kobo-courier download <project uid> --decrypt
```

Without a saved token, each command asks for it, and the window asks once each time it is
opened. A scheduled task can get it from the `KOBO_COURIER_TOKEN_MY_ACCOUNT` environment
variable, for an account called `my-account`.

`download` only downloads what is new or has changed, and carries on where it stopped
if it was interrupted. That includes the transcripts, the translations and the
qualitative analysis, even when the submission itself did not change. A new validation
status is saved without downloading anything else, and an edited submission keeps the
files it had already: only the new ones are downloaded.

If the server is slow or refuses to answer, see [Connections and server errors](connections.md).

---

← Previous: [Installation](installation.md) | [Index](README.md) | Next: [Encrypted projects](encryption.md) →
