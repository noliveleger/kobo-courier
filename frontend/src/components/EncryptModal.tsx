import { Alert, Button, Center, Group, Loader, Modal, Radio, Select, Stack, Text, TextInput } from '@mantine/core'
import { useEffect, useState } from 'react'
import { type EncryptionPlan, type Key, type Project, api } from '../api'
import { notifySuccess } from '../notify'
import { FilePicker } from './FilePicker'
import { NewKeyForm, OwnKeyForm } from './KeyForms'

const NEW_KEY = ':new'
const OWN_KEY = ':own'

interface EncryptModalProps {
  /** The ones that are not encrypted yet. Some of them cannot be. */
  projects: Project[]
  onClose: () => void
  onEncrypted: () => void
}

/** Deploys a project whose data is encrypted, from an XLSForm or from a project without submissions. */
export function EncryptModal({ projects, onClose, onEncrypted }: EncryptModalProps) {
  const [isNewProject, setIsNewProject] = useState(true)
  const [source, setSource] = useState('')
  const [plan, setPlan] = useState<EncryptionPlan>()
  const [keys, setKeys] = useState<Key[]>([])
  const [name, setName] = useState('')
  const [keyName, setKeyName] = useState<string | null>(null)
  const [error, setError] = useState<string>()
  const [isLoading, setIsLoading] = useState(false)

  useEffect(() => {
    // The plan of another project must not arrive after the one of this project
    let isObsolete = false
    setError(undefined)
    setPlan(undefined)
    if (source) {
      Promise.all([api.prepareEncryption(source), api.getKeys()]).then(
        ([newPlan, newKeys]) => {
          if (isObsolete) return
          setPlan(newPlan)
          setKeys(newKeys)
          setName(newPlan.name)
          setKeyName(newPlan.keyName)
        },
        (e) => !isObsolete && setError((e as Error).message),
      )
    }
    return () => {
      isObsolete = true
    }
  }, [source])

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
    <Modal opened onClose={onClose} title='Encrypt a project' size='lg'>
      <Stack>
        <Radio.Group
          label='Project to encrypt'
          value={isNewProject ? 'new' : 'existing'}
          onChange={(value) => {
            setIsNewProject(value === 'new')
            setSource('')
          }}
        >
          <Stack gap='xs' mt='xs'>
            <Radio value='new' label='A new project, from an XLSForm' disabled={isLoading} />
            <Radio
              value='existing'
              label='One of my projects, as long as it has no submissions'
              disabled={isLoading || !projects.length}
            />
          </Stack>
        </Radio.Group>
        {isNewProject ? (
          <FilePicker kind='xlsform' label='XLSForm' path={source} onChange={setSource} />
        ) : (
          <Select
            label='Project'
            placeholder='Choose a project'
            value={source || null}
            onChange={(value) => setSource(value ?? '')}
            disabled={isLoading}
            data={projects
              .map((item) => ({ ...item, refusal: getEncryptRefusal(item) }))
              // The ones that can be encrypted first
              .sort((a, b) => Number(Boolean(a.refusal)) - Number(Boolean(b.refusal)))
              .map((item) => ({
                value: item.uid,
                label: `${item.name} (${item.refusal ?? item.uid})`,
                disabled: Boolean(item.refusal),
              }))}
          />
        )}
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
            {keyName === NEW_KEY && <NewKeyForm defaultName={name} onCreated={chooseNewKey} />}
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

/** Why the data of a project that is not encrypted yet cannot be, if so. */
function getEncryptRefusal(project: Project) {
  if (project.encryptRefusal) return project.encryptRefusal
  if (project.submissionsCount === null) return 'your account cannot see all its submissions, it may not be empty'
  return project.submissionsCount > 0 ? 'it already has submissions' : null
}
