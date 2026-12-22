[← Index](README.md)

# Decrypting submissions

```shell
# Once for each project, unless kobo-courier encrypted it. The key stays where it is
kobo-courier keys add path/to/MyPrivateKey.pem --project <project uid>

# Then each time you want the new submissions
kobo-courier decrypt <project uid>
```

`kobo-courier projects` shows the UID of each project.

`decrypt` only downloads what is new or has changed, then decrypts it on your computer.
It carries on where it stopped if it was interrupted. A new validation status is saved
without downloading anything else, and an edited submission keeps the files it already
had: only the new ones are downloaded. With `--no-update`, nothing is downloaded, and
only what is already on this computer is decrypted.

In the window, "Decrypt" does the same, and "Last download" shows when a download last
went up to the end.

If the server is slow or refuses to answer, see [Connections and server errors](connections.md).

## If the project is not encrypted

```shell
kobo-courier download <project uid>
```

It is "Download" in the window, in the list of "All projects". It only gets what is new
or has changed too, and also saves the transcripts, the translations and the qualitative
analysis. To send the project to another account, see
[Copying a project](copy.md).

---

← Previous: [Encrypting a project](encryption.md) | [Index](README.md) | Next: [How the data is protected](protection.md) →
