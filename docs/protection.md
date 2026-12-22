[← Index](README.md)

# How the data is protected

Nothing here relies on keeping the method secret, only the private key: the code that
encrypts and decrypts is in [`crypto.py`](../src/kobo_courier/crypto.py).

## What is encrypted, and by whom

An encrypted form holds a public key. KoboCollect and Enketo use it to encrypt each
submission before it leaves the phone or the browser, in the format of ODK:

- A new AES-256 key for each submission encrypts its XML and each of its attachments.
- That key is encrypted with the public key of the form (RSA-OAEP, with SHA-256).
- A digest of the files (MD5), encrypted the same way, is the signature.

Only the private key can read them. KoboToolbox stores the submissions without being
able to read them, so it cannot show, export or analyze their content. kobo-courier
decrypts them on your computer.

KoboCollect and Enketo decide this format: kobo-courier cannot make it stronger without
them. What it chooses is the keys, and what it checks.

## The keys

**3072 bits.** The keys that kobo-courier creates are 3072-bit RSA keys. The
documentation of ODK shows 2048 bits, which NIST considers strong enough until 2030;
3072 bits is what it asks for after that. 2048-bit keys are still accepted, so
nothing needs to change in a project that uses one. A project can even have both:
each version of its form keeps the key it was deployed with, and each submission is
decrypted with its own.

KoboToolbox accepts 3072-bit keys, and Enketo encrypts with them. The same goes for
4096-bit and 8192-bit keys, which kobo-courier reads too, but each size up makes the
decryption slower: on a recent laptop, about 4 ms for each submission at 3072 bits,
65 ms at 8192 bits. None of these sizes has been tested with KoboCollect yet.

**The passphrase.** It protects the file of the private key with scrypt and AES-256,
in the standard PKCS #8 format. scrypt makes each guess slow and costly in memory
(N = 2<sup>14</sup>, r = 8, p = 5, so 16 MiB for each guess), which slows down whoever
tries passphrases one after the other. The length of the passphrase still matters
most. The `openssl` command reads these keys since version 3.

> [!NOTE]
> **macOS:** the `openssl` command that comes with the system is LibreSSL, which
> cannot read these keys. Install OpenSSL 3, e.g. with Homebrew, and use its `openssl`.

## What stays readable on the server

The envelope that the server stores in place of the data is not encrypted. It shows:

- the form and the version of the form,
- the identifier of the submission,
- the names of its attachments. Enketo keeps the name of the file that was chosen,
  with the time added: `photo.png` becomes `photo-22_19_10.png`.

The server also knows when each submission arrived, from which account if any, and
its size.

## What the signature proves

kobo-courier checks the signature of each submission that it decrypts, and lists those
whose signature is missing or does not match. A valid signature means that the files
are those that were encrypted: none missing, none changed, none swapped with those of
another submission.

It does not tell who sent the submission. The public key is in the form, so whoever
can open the form can encrypt a fake submission, with a valid signature. ODK says the
same of its format.

## When the key of a project changes

Whoever can edit the form can change its key, or remove it: a collaborator, someone
who has the password of the account, the administrators of the server. Most often it
is a mistake: an XLSForm imported again without its `settings` sheet removes the
encryption, and neither KoboCollect nor Enketo says anything. They encrypt with the
key that the form has, or not at all.

kobo-courier remembers which of your keys each project uses. When the deployed form
has another key, or none:

- `kobo-courier projects` marks it **key changed**. The window shows a red triangle next
  to it, and asks what to do before it decrypts or copies the project;
- `decrypt` and `download` warn and still download what is new;
- `copy` and `upload` refuse to upload anything to it, so that nothing goes to a key that
  is not yours.

If you made the change yourself, tell kobo-courier: `keys add path/to/NewPrivateKey.pem
--project <project uid>`, or `keys remove <name> --project <project uid>` if the project
does not use your keys anymore. The latter changes nothing on the server.

If the encryption was removed by mistake, put the public key back in the form and
deploy it again. The submissions received in the meantime stay readable on the
server, and KoboCollect uses the form it has until it downloads the new one: ask the
people who collect the data to update it.

It has limits:

- It only sees the change when you run kobo-courier, not when it happens.
- It only watches the projects that use one of your keys: encrypted with `encrypt`,
  decrypted with one of your keys, or linked with `keys add --project`.

## Before the data is encrypted

KoboCollect encrypts a submission when it is finalized. The drafts stay on the phone,
not encrypted. Once the submission is encrypted, KoboCollect tries to delete the copies
that are not, but ODK does not guarantee that they are all gone.

Enketo encrypts a submission in the browser before sending it, or before keeping it
there when it is offline. A draft, though, is kept in the browser as it is, not
encrypted, like in KoboCollect: on a computer that other people use, do not save
drafts of an encrypted form.

## On your computer

Decrypted submissions are saved in plain text, in the `decrypted` folder of each
project, see [Files](files.md). Encrypt the disk (BitLocker on Windows, FileVault on
macOS, LUKS on Linux), and delete the decrypted files once you no longer need them.

> [!NOTE]
> **macOS and Linux:** only your user can open the folders of the submissions.

To copy encrypted submissions to another project, kobo-courier decrypts them on your
computer and encrypts them again with the key of the other project, before anything is
uploaded. See [Copying a project](copy.md).

## What cannot be done

- If the private key is lost, or its passphrase forgotten, nobody can read the data:
  not kobo-courier, not KoboToolbox.
- RSA, whatever its size, would not resist a large enough quantum computer. If one is
  ever built, submissions stored on a server today could be read then. The format of
  ODK has no alternative to RSA yet.

---

← Previous: [Decrypting submissions](decrypt.md) | [Index](README.md) | Next: [Files](files.md) →
