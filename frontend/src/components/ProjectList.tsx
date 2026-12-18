import {
  ActionIcon,
  Alert,
  Button,
  Center,
  Group,
  Loader,
  Modal,
  ScrollArea,
  Stack,
  Table,
  Tabs,
  Text,
  TextInput,
  Title,
  Tooltip,
} from '@mantine/core'
import { useDidUpdate } from '@mantine/hooks'
import { IconHelpCircle, IconLock, IconPlus, IconRefresh, IconSearch, IconSend } from '@tabler/icons-react'
import { useCallback, useEffect, useState } from 'react'
import { type Account, CourierError, type Project, type Progress as PullProgress, api, listen } from '../api'
import { notifyError, notifyKeyAlert, notifySuccess } from '../notify'
import { plural } from '../plural'
import { EncryptModal } from './EncryptModal'
import { KeyAlertModal } from './KeyAlertModal'
import { KeyModal } from './KeyModal'
import { ProjectRow } from './ProjectRow'
import { PushModal } from './PushModal'
import { ZipModal } from './ZipModal'

export type ProjectTab = 'encryption' | 'transfer'

interface ProjectListProps {
  accounts: Account[]
  currentAccount: Account
  /** Changes each time that the registered keys may have changed. */
  keysRevision: number
  tab: ProjectTab
  onTabChange: (tab: ProjectTab) => void
}

const DESCRIPTIONS: Record<ProjectTab, string> = {
  encryption:
    'The projects whose data is encrypted. Their submissions are decrypted on this computer, once they are downloaded',
  transfer: 'Download the submissions of a project, then send them to another project, account or server',
}

export function ProjectList({ accounts, currentAccount, keysRevision, tab, onTabChange }: ProjectListProps) {
  const [projects, setProjects] = useState<Project[]>()
  const [error, setError] = useState<string>()
  const [search, setSearch] = useState('')
  const [runningUids, setRunningUids] = useState<string[]>([])
  const [cancellingUids, setCancellingUids] = useState<string[]>([])
  const [progresses, setProgresses] = useState<Record<string, PullProgress | undefined>>({})
  const [pauses, setPauses] = useState<Record<string, number>>({})
  // The one to download, although its key changed
  const [alertedProject, setAlertedProject] = useState<Project>()
  // `reason` is why its key cannot be used, if it is known
  const [keyRequest, setKeyRequest] = useState<{ project: Project; reason?: string; isNewKey?: boolean }>()
  const [isEncrypting, setIsEncrypting] = useState(false)
  const [sentProject, setSentProject] = useState<Project>()
  const [zipProject, setZipProject] = useState<Project>()
  const [report, setReport] = useState<{ name: string; text: string }>()

  const load = useCallback(async () => {
    setError(undefined)
    setProjects(undefined)
    try {
      setProjects(await api.getProjects())
    } catch (e) {
      setError((e as Error).message)
    }
  }, [])

  /** Unlike `load()`, keep what is shown in the meantime. */
  function refresh() {
    api.getProjects().then(setProjects, notifyError)
  }

  useEffect(() => {
    load()
  }, [load])
  useDidUpdate(refresh, [keysRevision])
  useEffect(
    () => listen('progress', (progress) => setProgresses((previous) => ({ ...previous, [progress.uid]: progress }))),
    [],
  )
  useEffect(() => listen('pause', ({ uid, seconds }) => setPauses((previous) => ({ ...previous, [uid]: seconds }))), [])
  useEffect(() => listen('warning', notifyError), [])

  function update(uid: string, changes: Partial<Project>) {
    setProjects((previous) => previous?.map((project) => (project.uid === uid ? { ...project, ...changes } : project)))
  }

  async function pull(project: Project) {
    // The last one may be about a transfer
    setProgresses((previous) => ({ ...previous, [project.uid]: undefined }))
    setPauses((previous) => ({ ...previous, [project.uid]: 0 }))
    setRunningUids((previous) => [...previous, project.uid])
    try {
      const { report, isCancelled, isComplete, newVersionsCount, supplementsCount, ...changes } = await api.pull(
        project.uid,
        project.isEncrypted,
      )
      const { downloadedCount, keyAlert } = changes
      update(project.uid, changes)
      // Otherwise, the user was told before the download
      if (keyAlert && !project.keyAlert) notifyKeyAlert(project.name, keyAlert)
      if (isCancelled) {
        notifySuccess(
          `${project.name}: cancelled`,
          `${plural(downloadedCount, 'submission')} on this computer. The next download carries on from there`,
        )
      } else if (isComplete) {
        const news = [`${downloadedCount.toLocaleString()} submissions up to date`]
        // All of them are new the first time
        if (project.downloadedCount > 0 && newVersionsCount > 0) news.push('New version of the form')
        if (supplementsCount > 0) news.push(`Transcripts, translations or analysis downloaded for ${supplementsCount}`)
        notifySuccess(project.name, news.join('. '))
      } else setReport({ name: project.name, text: report })
    } catch (e) {
      const code = e instanceof CourierError ? e.code : undefined
      if (code === 'MissingKeyError') setKeyRequest({ project })
      else if (code === 'MissingKeyFileError') setKeyRequest({ project, reason: (e as Error).message })
      else if (code !== 'CancelledError') notifyError(e)
    } finally {
      setRunningUids((previous) => previous.filter((uid) => uid !== project.uid))
      setCancellingUids((previous) => previous.filter((uid) => uid !== project.uid))
      setProgresses((previous) => ({ ...previous, [project.uid]: undefined }))
    }
  }

  async function cancel(uid: string) {
    setCancellingUids((previous) => [...previous, uid])
    try {
      await api.cancel(uid, null)
    } catch (e) {
      setCancellingUids((previous) => previous.filter((item) => item !== uid))
      notifyError(e)
    }
  }

  /** The user knows that a project is not encrypted anymore. */
  async function ignoreKeyAlert(project: Project) {
    setAlertedProject(undefined)
    try {
      await api.unlinkKeys(project.uid)
      update(project.uid, { keyAlert: null, keyNames: [] })
      notifySuccess(
        `${project.name}: no more warning`,
        project.stillEncryptedCount ? undefined : 'It is not encrypted, so it is only in the Transfer tab now',
      )
    } catch (e) {
      notifyError(e)
    }
  }

  function addKey(project: Project, keyName: string) {
    setKeyRequest(undefined)
    update(project.uid, { keyNames: [keyName] })
    pull(project)
  }

  if (error) {
    return (
      <Alert type='error' title='The projects could not be loaded'>
        <Stack align='flex-start'>
          {error}
          <Button variant='light' onClick={load}>
            Try again
          </Button>
        </Stack>
      </Alert>
    )
  }
  if (!projects) {
    return (
      <Center h={300}>
        <Loader aria-label='Loading the projects' />
      </Center>
    )
  }

  // The ones that are not encrypted anymore must not go unnoticed, nor what is left to decrypt
  const encryptedProjects = projects.filter(
    (project) => project.isEncrypted || project.keyAlert || project.stillEncryptedCount > 0,
  )
  const tabProjects = tab === 'encryption' ? encryptedProjects : projects
  const words = search.toLowerCase().split(/\s+/)
  const shownProjects = tabProjects
    .filter((project) =>
      words.every((word) =>
        `${project.name} ${project.owner} ${project.status} ${project.uid}`.toLowerCase().includes(word),
      ),
    )
    // A warning must not be out of sight, at the end of a long list
    .sort((a, b) => Number(Boolean(b.keyAlert)) - Number(Boolean(a.keyAlert)))

  return (
    <Stack h='100%' gap='md'>
      <Tabs value={tab} onChange={(value) => onTabChange(value as ProjectTab)}>
        <Tabs.List>
          <Tooltip label={DESCRIPTIONS.encryption} multiline w={320}>
            <Tabs.Tab
              value='encryption'
              leftSection={<IconLock size={16} />}
              rightSection={<IconHelpCircle size={16} />}
            >
              Encryption
            </Tabs.Tab>
          </Tooltip>
          <Tooltip label={DESCRIPTIONS.transfer} multiline w={320}>
            <Tabs.Tab value='transfer' leftSection={<IconSend size={16} />} rightSection={<IconHelpCircle size={16} />}>
              Transfer
            </Tabs.Tab>
          </Tooltip>
        </Tabs.List>
      </Tabs>
      {tab === 'encryption' && !encryptedProjects.length ? (
        <EncryptionIntro onEncrypt={() => setIsEncrypting(true)} onRefresh={load} />
      ) : (
        <>
          <Group justify='space-between'>
            <TextInput
              placeholder='Search'
              aria-label='Search for a project'
              leftSection={<IconSearch size={16} />}
              value={search}
              onChange={(event) => setSearch(event.currentTarget.value)}
              w={320}
            />
            <Group gap='xs'>
              <Button variant='transparent' leftSection={<IconRefresh size={16} />} onClick={load}>
                Refresh
              </Button>
              {tab === 'encryption' && (
                <Tooltip label='Encrypt a project'>
                  <ActionIcon aria-label='Encrypt a project' onClick={() => setIsEncrypting(true)}>
                    <IconPlus size={18} />
                  </ActionIcon>
                </Tooltip>
              )}
            </Group>
          </Group>
          <ScrollArea flex={1} bg='gray.9' style={{ borderRadius: 'var(--mantine-radius-md)' }}>
            <Table stickyHeader verticalSpacing='sm' horizontalSpacing='md' withRowBorders>
              <Table.Thead>
                <Table.Tr>
                  <Table.Th>Project</Table.Th>
                  <Table.Th>Status</Table.Th>
                  <Table.Th ta='right'>Submissions</Table.Th>
                  <Table.Th>On this computer</Table.Th>
                  <Table.Th />
                </Table.Tr>
              </Table.Thead>
              <Table.Tbody>
                {shownProjects.map((project) => (
                  <ProjectRow
                    key={project.uid}
                    project={project}
                    tab={tab}
                    isRunning={runningUids.includes(project.uid)}
                    isCancelling={cancellingUids.includes(project.uid)}
                    progress={progresses[project.uid]}
                    pause={pauses[project.uid]}
                    onCancel={() => cancel(project.uid)}
                    onOpenFolder={() => api.openFolder(project.uid).catch(notifyError)}
                    onPull={() => (project.keyAlert ? setAlertedProject(project) : pull(project))}
                    onPush={() => setSentProject(project)}
                    onSubmitZip={() => setZipProject(project)}
                  />
                ))}
              </Table.Tbody>
            </Table>
            {shownProjects.length === 0 && (
              <Center h={160}>
                <Text c='gray.3'>{tabProjects.length ? 'No project has this name' : 'No project yet'}</Text>
              </Center>
            )}
          </ScrollArea>
        </>
      )}
      {alertedProject && (
        <KeyAlertModal
          project={alertedProject}
          onChooseKey={() => {
            setAlertedProject(undefined)
            setKeyRequest({ project: alertedProject, isNewKey: true })
          }}
          onClose={() => setAlertedProject(undefined)}
          onDownload={() => {
            setAlertedProject(undefined)
            pull(alertedProject)
          }}
          onIgnore={() => ignoreKeyAlert(alertedProject)}
        />
      )}
      {keyRequest && (
        <KeyModal
          project={keyRequest.project}
          reason={keyRequest.reason}
          isNewKey={keyRequest.isNewKey}
          onAdded={(keyName) => addKey(keyRequest.project, keyName)}
          onClose={() => setKeyRequest(undefined)}
        />
      )}
      {isEncrypting && (
        <EncryptModal
          projects={projects.filter((project) => !project.isEncrypted)}
          onClose={() => setIsEncrypting(false)}
          onEncrypted={() => {
            setIsEncrypting(false)
            load()
          }}
        />
      )}
      {sentProject && (
        <PushModal
          accounts={accounts}
          currentAccount={currentAccount}
          project={sentProject}
          onClose={() => setSentProject(undefined)}
          onPushed={refresh}
        />
      )}
      {zipProject && (
        <ZipModal
          accountName={currentAccount.name}
          project={zipProject}
          onClose={() => setZipProject(undefined)}
          onPushed={refresh}
        />
      )}
      <Modal opened={Boolean(report)} onClose={() => setReport(undefined)} title={report?.name} size='lg'>
        <Text style={{ whiteSpace: 'pre-wrap' }}>{report?.text}</Text>
      </Modal>
    </Stack>
  )
}

/** Shown instead of the list, as long as no project is encrypted. */
function EncryptionIntro({ onEncrypt, onRefresh }: { onEncrypt: () => void; onRefresh: () => void }) {
  return (
    <Center flex={1} bg='gray.9' p='xl' style={{ borderRadius: 'var(--mantine-radius-md)' }}>
      <Stack align='center' maw={520} ta='center'>
        <IconLock size={48} stroke={1.5} color='var(--mantine-color-blue-5)' />
        <Title order={2} size='h3'>
          Encrypt the data of a project
        </Title>
        <Text>
          Each submission is encrypted on the phone or in the browser, before it is sent. Only your private key can read
          it, on this computer: KoboToolbox cannot.
        </Text>
        <Button size='lg' leftSection={<IconLock size={18} />} onClick={onEncrypt}>
          Encrypt a project
        </Button>
        <Button variant='transparent' leftSection={<IconRefresh size={16} />} onClick={onRefresh}>
          Refresh
        </Button>
      </Stack>
    </Center>
  )
}
