import { Alert, Button, Center, Group, Loader, Modal, Select, Stack, Text, TextInput } from '@mantine/core'
import { useCallback, useEffect, useState } from 'react'
import { type EncryptionPlan, type Key, type Project, api } from '../api'
import { notifySuccess } from '../notify'
import { FilePicker } from './FilePicker'
import { NewKeyForm, OwnKeyForm } from './KeyForms'

const NEW_KEY = ':new'
const OWN_KEY = ':own'

interface EncryptModalProps {
  /** A project without submissions. Otherwise, an XLSForm is asked for. */
  project?: Project
  onClose: () => void
  onEncrypted: () => void
}

/** Deploys a project whose data is encrypted. */
export function EncryptModal({ project, onClose, onEncrypted }: EncryptModalProps) {
  const [source, setSource] = useState(project?.uid ?? '')
  const [plan, setPlan] = useState<EncryptionPlan>()
  const [keys, setKeys] = useState<Key[]>([])
  const [name, setName] = useState('')
  const [keyName, setKeyName] = useState<string | null>(null)
  const [error, setError] = useState<string>()
  const [isLoading, setIsLoading] = useState(false)

  const prepare = useCallback(async (newSource: string) => {
    setError(undefined)
    setPlan(undefined)
    try {
      const [newPlan, newKeys] = await Promise.all([api.prepareEncryption(newSource), api.getKeys()])
      setPlan(newPlan)
      setKeys(newKeys)
      setName(newPlan.name)
      setKeyName(newPlan.keyName)
    } catch (e) {
      setError((e as Error).message)
    }
  }, [])

  useEffect(() => {
    if (source) prepare(source)
  }, [source, prepare])

  async function chooseNewKey(newKeyName: string) {
    setKeys(await api.getKeys())
    setKeyName(newKeyName)
  }

  async function encrypt() {
    setError(undefined)
    setIsLoading(true)
    try {
      const { name: projectName } = await api.encrypt(source, name, plan?.hasPublicKey ? null : keyName)
      notifySuccess(projectName, 'The project is deployed, its data is encrypted')
      onEncrypted()
    } catch (e) {
      setError((e as Error).message)
      setIsLoading(false)
    }
  }

  const isAddingKey = keyName === NEW_KEY || keyName === OWN_KEY

  return (
    <Modal opened onClose={onClose} title={project ? `Encrypt ${project.name}` : 'New encrypted project'} size='lg'>
      <Stack>
        {!project && <FilePicker kind='xlsform' label='XLSForm' path={source} onChange={setSource} />}
        {source && !plan && !error && (
          <Center h={120}>
            <Loader />
          </Center>
        )}
        {plan && (
          <>
            <TextInput
              label='Name of the project'
              value={name}
              onChange={(event) => setName(event.currentTarget.value)}
              required
            />
            {plan.hasPublicKey ? (
              <Text>
                This form already has a public key, which is kept.
                {plan.keyName
                  ? ` Its private key is ${plan.keyName}.`
                  : ' Its private key will be asked for when you download the data.'}
              </Text>
            ) : (
              <Select
                label='Key'
                placeholder='Choose the key that encrypts the data'
                searchable={false}
                value={keyName}
                onChange={setKeyName}
                data={[
                  ...keys.map((key) => ({ value: key.name, label: key.name })),
                  { value: NEW_KEY, label: 'Create new keys…' },
                  { value: OWN_KEY, label: 'Another key that I have…' },
                ]}
              />
            )}
            {keyName === NEW_KEY && <NewKeyForm filename={`${name || 'private-key'}.pem`} onCreated={chooseNewKey} />}
            {keyName === OWN_KEY && <OwnKeyForm register={api.registerKey} onAdded={chooseNewKey} />}
            {!isAddingKey && (
              <Alert type='warning'>
                The data can only be read with the private key. If that key is lost, nobody can recover the data, not
                even KoboToolbox.
              </Alert>
            )}
          </>
        )}
        {error && <Alert type='error'>{error}</Alert>}
        {!isAddingKey && (
          <Group justify='flex-end'>
            <Button
              onClick={encrypt}
              loading={isLoading}
              disabled={!name || !(plan?.hasPublicKey || (plan && keyName))}
            >
              Deploy the project
            </Button>
          </Group>
        )}
      </Stack>
    </Modal>
  )
}
