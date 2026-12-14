import { Alert, Button, Checkbox, Group, PasswordInput, Stack, Text } from '@mantine/core'
import { type FormEvent, useEffect, useState } from 'react'
import { CourierError, api } from '../api'
import { FilePicker } from './FilePicker'

interface OwnKeyFormProps {
  /** Registers the key, and returns its name. */
  register: (path: string, passphrase: string, isSaved: boolean) => Promise<string>
  onAdded: (name: string) => void
}

/** Asks where a private key is, then for its passphrase if it turns out that it has one. */
export function OwnKeyForm({ register, onAdded }: OwnKeyFormProps) {
  const [path, setPath] = useState('')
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
      onAdded(await register(path, passphrase, isSaved))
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
            setPassphrase('')
            setNeedsPassphrase(false)
            setError(undefined)
          }}
        />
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
          <Button type='submit' disabled={!path} loading={isLoading}>
            Use this key
          </Button>
        </Group>
      </Stack>
    </form>
  )
}

interface NewKeyFormProps {
  /** What to call the file. */
  filename: string
  onCreated: (name: string) => void
}

/** Creates a private key and its public key. */
export function NewKeyForm({ filename, onCreated }: NewKeyFormProps) {
  const [path, setPath] = useState('')
  const [passphrase, setPassphrase] = useState('')
  const [repeatedPassphrase, setRepeatedPassphrase] = useState('')
  const [isSaved, setIsSaved] = useState(true)
  const [error, setError] = useState<string>()
  const [isLoading, setIsLoading] = useState(false)
  const isRepeated = passphrase === repeatedPassphrase

  // In the folder of the application, unless the user chooses another place
  useEffect(() => {
    api.getNewKeyPath(filename).then(setPath, (e) => setError((e as Error).message))
  }, [filename])

  async function submit(event: FormEvent) {
    event.preventDefault()
    setError(undefined)
    setIsLoading(true)
    try {
      onCreated(await api.createKey(path, passphrase, isSaved))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setIsLoading(false)
    }
  }

  return (
    <form onSubmit={submit}>
      <Stack gap='md'>
        <FilePicker
          kind='new-key'
          label='Where to save the private key'
          description='In the folder of the application, unless you choose another place'
          path={path}
          filename={filename}
          onChange={setPath}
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
          <Button type='submit' disabled={!path || (Boolean(passphrase) && !isRepeated)} loading={isLoading}>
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
