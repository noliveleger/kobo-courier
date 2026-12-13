import { ActionIcon, Button, Center, Code, Group, Loader, Modal, Stack, Table, Text, Tooltip } from '@mantine/core'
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

  return (
    <Modal opened onClose={view === 'list' ? onClose : () => setView('list')} title={TITLES[view]} size='lg'>
      {view === 'new' && <NewKeyForm filename='private-key.pem' onCreated={showNewKey} />}
      {view === 'own' && <OwnKeyForm register={api.registerKey} onAdded={showNewKey} />}
      {view === 'list' && (
        <Stack>
          <Text>
            The application only knows where these keys are. Their files stay where you put them, and are never sent.
          </Text>
          {keys ? (
            <KeyTable keys={keys} onRemove={(name) => api.removeKey(name).then(load, notifyError)} />
          ) : (
            <Center h={120}>
              <Loader />
            </Center>
          )}
          <Group justify='flex-end'>
            <Button variant='light' onClick={() => setView('own')}>
              Add a key that I have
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

function KeyTable({ keys, onRemove }: { keys: Key[]; onRemove: (name: string) => void }) {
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
              <Code>{key.fingerprint}</Code>
            </Table.Td>
            <Table.Td>
              {key.projects.map((project) => (
                <Text key={project} size='sm'>
                  {project}
                </Text>
              ))}
            </Table.Td>
            <Table.Td ta='right'>
              <Tooltip label='Forget this key. Its file is kept'>
                <ActionIcon variant='transparent' aria-label={`Forget ${key.name}`} onClick={() => onRemove(key.name)}>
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
