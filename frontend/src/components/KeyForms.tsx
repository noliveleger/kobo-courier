import { Alert, Button, Checkbox, Group, PasswordInput, Stack, Text, TextInput } from '@mantine/core'
import { type FormEvent, useEffect, useState } from 'react'
import { CourierError, api } from '../api'
import { FilePicker } from './FilePicker'

interface OwnKeyFormProps {
  /** Registers the key, and returns its name. */
  register: (path: string, name: string, passphrase: string, isSaved: boolean) => Promise<string>
  onAdded: (name: string) => void
}

/** Asks where a private key is, then for its passphrase if it turns out that it has one. */
export function OwnKeyForm({ register, onAdded }: OwnKeyFormProps) {
  const [path, setPath] = useState('')
  const [name, setName] = useState('')
  const [needsPassphrase, setNeedsPassphrase] = useState(false)
  const [passphrase, setPassphrase] = useState('')
  const [isSaved, setIsSaved] = useState(true)
  const [error, setError] = useState<string>()
  const [isLoading, setIsLoading] = useState(false)

  async function submit(event: FormEvent) {
    event.preventDefault()
    setError(undefined)
    setIsLoading(true)
    try {
      onAdded(await register(path, name.trim(), passphrase, isSaved))
    } catch (e) {
      const isProtected = e instanceof CourierError && e.code === 'PassphraseError'
      // Not an error the first time, nobody said that the key has one
      if (!isProtected || needsPassphrase) setError((e as Error).message)
      if (isProtected) setNeedsPassphrase(true)
    } finally {
      setIsLoading(false)
    }
  }

  return (
    <form onSubmit={submit}>
      <Stack gap='md'>
        <FilePicker
          kind='key'
          label='Private key'
          path={path}
          onChange={(newPath) => {
            setPath(newPath)
            // The name of the file, without its folder and its extension
            setName(suggestKeyName(newPath.replace(/^.*[\\/]/, '').replace(/\.[^.]*$/, '')))
            setPassphrase('')
            setNeedsPassphrase(false)
            setError(undefined)
          }}
        />
        {path && <KeyNameInput name={name} onChange={setName} />}
        {needsPassphrase && (
          <>
            <PasswordInput
              label='Passphrase of the key'
              value={passphrase}
              onChange={(event) => setPassphrase(event.currentTarget.value)}
              required
            />
            <RememberCheckbox isSaved={isSaved} onChange={setIsSaved} />
          </>
        )}
        {error && <Alert type='error'>{error}</Alert>}
        <Group justify='flex-end'>
          <Button type='submit' disabled={!path || !name.trim() || Boolean(getNameError(name))} loading={isLoading}>
            Use this key
          </Button>
        </Group>
      </Stack>
    </form>
  )
}

interface NewKeyFormProps {
  /** What the name of the key comes from, e.g. the name of its project. */
  defaultName?: string
  onCreated: (name: string) => void
}

/** Creates a private key and its public key. */
export function NewKeyForm({ defaultName = '', onCreated }: NewKeyFormProps) {
  const [name, setName] = useState(suggestKeyName(defaultName))
  const [isNameChosen, setIsNameChosen] = useState(false)
  const [path, setPath] = useState('')
  const [isPathChosen, setIsPathChosen] = useState(false)
  const [passphrase, setPassphrase] = useState('')
  const [repeatedPassphrase, setRepeatedPassphrase] = useState('')
  const [isSaved, setIsSaved] = useState(true)
  const [error, setError] = useState<string>()
  const [isLoading, setIsLoading] = useState(false)
  const isRepeated = passphrase === repeatedPassphrase

  useEffect(() => {
    if (!isNameChosen) setName(suggestKeyName(defaultName))
  }, [defaultName, isNameChosen])

  // In the folder of the application, and called like the key, unless the user chooses
  useEffect(() => {
    if (isPathChosen) return
    let isCurrent = true
    api.getNewKeyPath(suggestKeyName(name)).then(
      (newPath) => isCurrent && setPath(newPath),
      (e) => setError((e as Error).message),
    )
    return () => {
      isCurrent = false
    }
  }, [name, isPathChosen])

  async function submit(event: FormEvent) {
    event.preventDefault()
    setError(undefined)
    setIsLoading(true)
    try {
      onCreated(await api.createKey(path, name.trim(), passphrase, isSaved))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setIsLoading(false)
    }
  }

  return (
    <form onSubmit={submit}>
      <Stack gap='md'>
        <KeyNameInput
          name={name}
          onChange={(newName) => {
            setName(newName)
            setIsNameChosen(true)
          }}
        />
        <FilePicker
          kind='new-key'
          label='Where to save the private key'
          description='In the folder of the application, unless you choose another place'
          path={path}
          filename={`${suggestKeyName(name)}.pem`}
          onChange={(newPath) => {
            setPath(newPath)
            setIsPathChosen(true)
          }}
        />
        <PasswordInput
          label='Passphrase'
          description='Optional. Without one, whoever gets the file can read the data'
          value={passphrase}
          onChange={(event) => setPassphrase(event.currentTarget.value)}
        />
        {passphrase && (
          <>
            <PasswordInput
              label='Repeat the passphrase'
              value={repeatedPassphrase}
              error={!isRepeated && repeatedPassphrase ? 'The two passphrases are different' : undefined}
              onChange={(event) => setRepeatedPassphrase(event.currentTarget.value)}
              required
            />
            <RememberCheckbox isSaved={isSaved} onChange={setIsSaved} />
          </>
        )}
        <Alert type='warning'>
          <Text>
            Keep a copy of this file in a safe place{passphrase && ', and do not lose its passphrase'}. Without it,
            nobody can read the data, not even KoboToolbox.
          </Text>
        </Alert>
        {error && <Alert type='error'>{error}</Alert>}
        <Group justify='flex-end'>
          <Button
            type='submit'
            disabled={!path || !name.trim() || Boolean(getNameError(name)) || (Boolean(passphrase) && !isRepeated)}
            loading={isLoading}
          >
            Create the keys
          </Button>
        </Group>
      </Stack>
    </form>
  )
}

function RememberCheckbox({ isSaved, onChange }: { isSaved: boolean; onChange: (isSaved: boolean) => void }) {
  return (
    <Checkbox
      label='Let the system remember it'
      checked={isSaved}
      onChange={(event) => onChange(event.currentTarget.checked)}
    />
  )
}

/** Same as `suggest_key_name()` in Python: a name can be typed in a command without quotes. */
function suggestKeyName(text: string) {
  return text.trim().replace(/\s+/g, '-') || 'private-key'
}

/** Same as `check_key_name()` in Python. */
function getNameError(name: string) {
  return /\s/.test(name.trim()) ? `No spaces, e.g. ${suggestKeyName(name)}` : undefined
}

function KeyNameInput({ name, onChange }: { name: string; onChange: (name: string) => void }) {
  return (
    <TextInput
      label='Name of the key'
      description='Your choice, without spaces, e.g. survey-2026'
      value={name}
      error={getNameError(name)}
      onChange={(event) => onChange(event.currentTarget.value)}
      required
    />
  )
}
