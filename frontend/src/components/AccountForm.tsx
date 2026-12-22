import { Alert, Button, Group, PasswordInput, Select, Stack, Text, TextInput } from '@mantine/core'
import { type FormEvent, useState } from 'react'
import { type AppState, api } from '../api'
import { RememberCheckbox } from './RememberCheckbox'

const PRIVATE_SERVER = 'private'
const SERVER_LABELS: Record<string, string> = { global: 'Global', eu: 'European Union' }

interface AccountFormProps {
  servers: AppState['servers']
  onAdded: (state: AppState) => void
}

export function AccountForm({ servers, onAdded }: AccountFormProps) {
  const [server, setServer] = useState('global')
  const [kpiUrl, setKpiUrl] = useState('')
  const [openrosaUrl, setOpenrosaUrl] = useState('')
  const [name, setName] = useState('')
  const [token, setToken] = useState('')
  const [isTokenSaved, setIsTokenSaved] = useState(false)
  const [error, setError] = useState<string>()
  const [isLoading, setIsLoading] = useState(false)
  const isPrivate = server === PRIVATE_SERVER
  const address = isPrivate ? kpiUrl : servers[server]

  async function submit(event: FormEvent) {
    event.preventDefault()
    setError(undefined)
    setIsLoading(true)
    try {
      onAdded(await api.addAccount(name, isPrivate ? kpiUrl : server, openrosaUrl, token, isTokenSaved))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setIsLoading(false)
    }
  }

  return (
    <form onSubmit={submit}>
      <Stack gap='md'>
        <Select
          label='Server'
          searchable={false}
          value={server}
          onChange={(value) => setServer(value ?? 'global')}
          data={[
            ...Object.entries(servers).map(([value, url]) => ({
              value,
              label: `${SERVER_LABELS[value] ?? value} (${new URL(url).host})`,
            })),
            { value: PRIVATE_SERVER, label: 'Another server' },
          ]}
        />
        {isPrivate && (
          <>
            <TextInput
              label='Address of KoboToolbox'
              placeholder='https://kf.example.org'
              value={kpiUrl}
              onChange={(event) => setKpiUrl(event.currentTarget.value)}
              required
            />
            <TextInput
              label='Address that receives the submissions'
              placeholder='https://kc.example.org'
              value={openrosaUrl}
              onChange={(event) => setOpenrosaUrl(event.currentTarget.value)}
              required
            />
          </>
        )}
        <TextInput
          label='Alias'
          description='What to call this account in KoboCourier, without spaces'
          placeholder='work'
          value={name}
          onChange={(event) => setName(event.currentTarget.value)}
          required
        />
        <PasswordInput
          label='API token'
          description={
            <Text span size='xs'>
              In KoboToolbox{address ? ` (${address})` : ''}, under Account settings &gt; Security
            </Text>
          }
          value={token}
          onChange={(event) => setToken(event.currentTarget.value)}
          required
        />
        <RememberCheckbox secret='API token' isSaved={isTokenSaved} onChange={setIsTokenSaved} />
        {error && <Alert type='error'>{error}</Alert>}
        <Group justify='flex-end'>
          <Button type='submit' loading={isLoading}>
            Add the account
          </Button>
        </Group>
      </Stack>
    </form>
  )
}
