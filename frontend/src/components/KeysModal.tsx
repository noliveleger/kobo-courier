import {
  ActionIcon,
  Alert,
  Button,
  Center,
  Checkbox,
  Code,
  Group,
  Loader,
  Modal,
  Stack,
  Table,
  Text,
  Tooltip,
} from '@mantine/core'
import { IconPlus, IconTrash } from '@tabler/icons-react'
import { useCallback, useEffect, useState } from 'react'
import { type Key, api } from '../api'
import { notifyError, notifySuccess } from '../notify'
import { NewKeyForm, OwnKeyForm } from './KeyForms'

type View = 'list' | 'new' | 'own'

const TITLES: Record<View, string> = { list: 'Private keys', new: 'Create keys', own: 'Add a private key' }

export function KeysModal({ onClose }: { onClose: () => void }) {
  const [keys, setKeys] = useState<Key[]>()
  const [view, setView] = useState<View>('list')
  // The one that the user is asked about
  const [removedKey, setRemovedKey] = useState<Key>()

  const load = useCallback(() => {
    api.getKeys().then(setKeys, notifyError)
  }, [])
  useEffect(() => {
    load()
  }, [load])

  function showNewKey(name: string) {
    notifySuccess(`The key ${name} is ready`)
    setView('list')
    load()
  }

  if (removedKey) {
    return (
      <Modal opened onClose={() => setRemovedKey(undefined)} title={`Forget ${removedKey.name}?`} size='lg'>
        <RemoveKeyForm
          removedKey={removedKey}
          onCancel={() => setRemovedKey(undefined)}
          onRemoved={() => {
            setRemovedKey(undefined)
            load()
          }}
        />
      </Modal>
    )
  }

  return (
    <Modal opened onClose={view === 'list' ? onClose : () => setView('list')} title={TITLES[view]} size='lg'>
      {view === 'new' && <NewKeyForm onCreated={showNewKey} />}
      {view === 'own' && <OwnKeyForm register={api.registerKey} onAdded={showNewKey} />}
      {view === 'list' && (
        <Stack>
          <Text>
            A private key is a file on your computer. It is needed to decrypt the data of your projects: without it,
            nobody can. KoboCourier remembers where the file is, and never sends it to KoboToolbox nor anywhere else.
          </Text>
          {keys ? (
            <KeyTable keys={keys} onRemove={setRemovedKey} />
          ) : (
            <Center h={120}>
              <Loader />
            </Center>
          )}
          <Text size='sm' c='gray.2'>
            You can create the key of a project while you encrypt it. Here, you can also create one in advance, or add
            one that you already have, e.g. for a project that was encrypted on another computer.
          </Text>
          <Group justify='flex-end'>
            <Button variant='light' onClick={() => setView('own')}>
              Add an existing key
            </Button>
            <Button leftSection={<IconPlus size={16} />} onClick={() => setView('new')}>
              Create keys
            </Button>
          </Group>
        </Stack>
      )}
    </Modal>
  )
}

function KeyTable({ keys, onRemove }: { keys: Key[]; onRemove: (key: Key) => void }) {
  if (!keys.length) return <Text c='gray.3'>No key yet</Text>

  return (
    <Table withRowBorders verticalSpacing='sm'>
      <Table.Thead>
        <Table.Tr>
          <Table.Th>Key</Table.Th>
          <Table.Th>Projects</Table.Th>
          <Table.Th />
        </Table.Tr>
      </Table.Thead>
      <Table.Tbody>
        {keys.map((key) => (
          <Table.Tr key={key.name}>
            <Table.Td>
              <Text fw={500}>{key.name}</Text>
              <Text size='xs' c={key.files.length ? 'gray.2' : 'red.5'} style={{ overflowWrap: 'anywhere' }}>
                {key.files.length ? key.path : `Not there anymore: ${key.path}`}
              </Text>
              <Text size='xs' c='gray.2'>
                Fingerprint: <Code>{key.fingerprint}</Code>
              </Text>
            </Table.Td>
            <Table.Td>
              {key.projects.map((project) => (
                <Text key={project} size='sm'>
                  {project}
                </Text>
              ))}
            </Table.Td>
            <Table.Td ta='right'>
              <Tooltip label='Forget this key'>
                <ActionIcon variant='transparent' aria-label={`Forget ${key.name}`} onClick={() => onRemove(key)}>
                  <IconTrash size={18} />
                </ActionIcon>
              </Tooltip>
            </Table.Td>
          </Table.Tr>
        ))}
      </Table.Tbody>
    </Table>
  )
}

interface RemoveKeyFormProps {
  removedKey: Key
  onCancel: () => void
  onRemoved: () => void
}

function RemoveKeyForm({ removedKey, onCancel, onRemoved }: RemoveKeyFormProps) {
  const { name, projects, path, files } = removedKey
  const [withFiles, setWithFiles] = useState(false)
  const [isRemoving, setIsRemoving] = useState(false)

  async function remove() {
    setIsRemoving(true)
    try {
      await api.removeKey(name, withFiles)
      notifySuccess(withFiles ? `The key ${name} is deleted` : `The key ${name} is forgotten`)
      onRemoved()
    } catch (e) {
      notifyError(e)
      setIsRemoving(false)
    }
  }

  return (
    <Stack>
      <Text>
        {projects.length
          ? `Until you add this key again, the application cannot decrypt the data of ${projects.join(', ')}.`
          : 'No known project uses this key.'}
      </Text>
      <Checkbox
        label='Delete its files too'
        description={
          files.length
            ? files.map((file) => (
                <Text key={file} span display='block' inherit style={{ overflowWrap: 'anywhere' }}>
                  {file}
                </Text>
              ))
            : `Not possible: this key is not at ${path} anymore`
        }
        checked={withFiles}
        disabled={!files.length || isRemoving}
        onChange={(event) => setWithFiles(event.currentTarget.checked)}
      />
      {withFiles && (
        <Alert type='error'>
          This cannot be undone. Without another copy of the private key, nobody will ever be able to decrypt the data
          encrypted with it, not even KoboToolbox.
        </Alert>
      )}
      <Group justify='flex-end'>
        <Button variant='outline' onClick={onCancel} disabled={isRemoving}>
          Cancel
        </Button>
        <Button variant='danger' onClick={remove} loading={isRemoving}>
          {withFiles ? 'Delete the key' : 'Forget the key'}
        </Button>
      </Group>
    </Stack>
  )
}
