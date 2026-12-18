import {
  ActionIcon,
  Box,
  Button,
  Center,
  Group,
  Loader,
  Menu,
  Modal,
  Paper,
  Stack,
  Text,
  Title,
  Tooltip,
} from '@mantine/core'
import { IconCheck, IconChevronDown, IconKey, IconPlus, IconSettings, IconTrash } from '@tabler/icons-react'
import { useEffect, useState } from 'react'
import { type AppState, api } from './api'
import icon from './assets/icon.svg'
import symbol from './assets/symbol.svg'
import { AccountForm } from './components/AccountForm'
import { ErrorBoundary } from './components/ErrorBoundary'
import { KeysModal } from './components/KeysModal'
import { ProjectList, type ProjectTab } from './components/ProjectList'
import { QuestionModal } from './components/QuestionModal'
import { SettingsModal } from './components/SettingsModal'
import { notifyError } from './notify'

export function App() {
  const [state, setState] = useState<AppState>()
  const [isAdding, setIsAdding] = useState(false)
  const [isForgetting, setIsForgetting] = useState(false)
  const [hasKeys, setHasKeys] = useState(false)
  // Changes each time that the registered keys may have changed
  const [keysRevision, setKeysRevision] = useState(0)
  const [hasSettings, setHasSettings] = useState(false)
  // Here, so that it stays the same with another account
  const [tab, setTab] = useState<ProjectTab>('encryption')
  const current = state?.accounts.find((account) => account.isCurrent) ?? state?.accounts[0]

  useEffect(() => {
    api.getState().then(setState, notifyError)
  }, [])

  function change(promise: Promise<AppState>) {
    promise.then(setState, notifyError)
  }

  if (!state) {
    return (
      <Center h='100vh'>
        <Loader aria-label='Loading' />
      </Center>
    )
  }

  if (!current) {
    return (
      <Center mih='100vh' bg='gray.7' p='xl'>
        <Paper p='xl' w={480}>
          <Stack>
            <Group gap='xs'>
              <img src={icon} alt='' width={40} />
              <Title order={1} size='h3'>
                Welcome to KoboCourier
              </Title>
            </Group>
            <Text>Connect your KoboToolbox account to download and decrypt your submissions.</Text>
            <AccountForm servers={state.servers} onAdded={setState} />
          </Stack>
        </Paper>
      </Center>
    )
  }

  return (
    <Stack h='100vh' gap={0} bg='gray.7'>
      <Group component='header' justify='space-between' px='xl' py='sm' bg='gray.1'>
        <Group gap='xs'>
          <img src={symbol} alt='' width={32} />
          <Text c='white' fw={500} size='lg'>
            KoboCourier
          </Text>
        </Group>
        <Group gap='xs'>
          <Menu position='bottom-end' width={320}>
            <Menu.Target>
              <Button variant='outline' rightSection={<IconChevronDown size={16} />}>
                {current.name} ({current.username})
              </Button>
            </Menu.Target>
            <Menu.Dropdown>
              <Menu.Label>Accounts</Menu.Label>
              {state.accounts.map((account) => (
                <Menu.Item
                  key={account.name}
                  leftSection={<IconCheck size={16} visibility={account === current ? 'visible' : 'hidden'} />}
                  onClick={() => account !== current && change(api.useAccount(account.name))}
                >
                  {account.name}
                  <Text size='xs' c='gray.3'>
                    {account.username}, {new URL(account.kpiUrl).host}
                  </Text>
                </Menu.Item>
              ))}
              <Menu.Divider />
              <Menu.Item leftSection={<IconPlus size={16} />} onClick={() => setIsAdding(true)}>
                Add an account…
              </Menu.Item>
              <Menu.Divider />
              <Menu.Item leftSection={<IconKey size={16} />} onClick={() => setHasKeys(true)}>
                Private keys…
              </Menu.Item>
              <Menu.Divider />
              <Menu.Item leftSection={<IconTrash size={16} />} onClick={() => setIsForgetting(true)}>
                Forget {current.name}…
              </Menu.Item>
            </Menu.Dropdown>
          </Menu>
          <Tooltip label='Settings of the account'>
            <ActionIcon
              variant='outline'
              aria-label={`Settings of ${current.name}`}
              onClick={() => setHasSettings(true)}
            >
              <IconSettings size={18} />
            </ActionIcon>
          </Tooltip>
        </Group>
      </Group>
      <Box component='main' flex={1} mih={0} p='xl'>
        {/* Another account has other projects, so the list starts again from nothing */}
        <ErrorBoundary key={current.name}>
          <ProjectList
            accounts={state.accounts}
            currentAccount={current}
            keysRevision={keysRevision}
            tab={tab}
            onTabChange={setTab}
          />
        </ErrorBoundary>
      </Box>
      <Text component='footer' size='xs' c='gray.3' px='xl' pb='sm' truncate>
        Submissions are saved in {state.storageDir}
      </Text>
      <Modal opened={isAdding} onClose={() => setIsAdding(false)} title='Add an account'>
        <AccountForm
          servers={state.servers}
          onAdded={(newState) => {
            setState(newState)
            setIsAdding(false)
          }}
        />
      </Modal>
      <Modal opened={isForgetting} onClose={() => setIsForgetting(false)} title={`Forget ${current.name}?`}>
        <Stack>
          <Text>
            Its API token is removed from this computer. The submissions that you downloaded are kept, and nothing
            changes on the server.
          </Text>
          <Group justify='flex-end'>
            <Button variant='outline' onClick={() => setIsForgetting(false)}>
              Cancel
            </Button>
            <Button
              variant='danger'
              onClick={() => {
                setIsForgetting(false)
                change(api.removeAccount(current.name))
              }}
            >
              Forget the account
            </Button>
          </Group>
        </Stack>
      </Modal>
      {hasKeys && (
        <KeysModal
          onClose={() => {
            setHasKeys(false)
            setKeysRevision((previous) => previous + 1)
          }}
        />
      )}
      {hasSettings && (
        <SettingsModal
          account={current}
          maxThreads={state.maxThreads}
          onChange={setState}
          onClose={() => setHasSettings(false)}
        />
      )}
      <QuestionModal />
    </Stack>
  )
}
