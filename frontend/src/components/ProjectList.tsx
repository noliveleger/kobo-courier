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
import { IconLock, IconPlus, IconRefresh, IconSearch, IconSend } from '@tabler/icons-react'
import { useCallback, useEffect, useState } from 'react'
import { type Account, CourierError, type Project, type Progress as PullProgress, api, listen } from '../api'
import { notifyError, notifyKeyAlert, notifySuccess } from '../notify'
import { plural } from '../plural'
import { getEncryptRefusal } from '../refusals'
import { EncryptModal } from './EncryptModal'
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
  encryption: 'Submissions are decrypted on this computer, once they are downloaded.',
  transfer: 'Download the submissions, then send them to another project, account or server.',
}

export function ProjectList({ accounts, currentAccount, keysRevision, tab, onTabChange }: ProjectListProps) {
  const [projects, setProjects] = useState<Project[]>()
  const [error, setError] = useState<string>()
  const [search, setSearch] = useState('')
  const [runningUids, setRunningUids] = useState<string[]>([])
  const [cancellingUids, setCancellingUids] = useState<string[]>([])
  const [progresses, setProgresses] = useState<Record<string, PullProgress | undefined>>({})
  const [pauses, setPauses] = useState<Record<string, number>>({})
  const [projectWithoutKey, setProjectWithoutKey] = useState<Project>()
  // Without a project, it asks for one, or for an XLSForm
  const [encryption, setEncryption] = useState<{ project?: Project }>()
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
      if (keyAlert) notifyKeyAlert(project.name, keyAlert)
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
      if (e instanceof CourierError && e.code === 'MissingKeyError') setProjectWithoutKey(project)
      else if (!(e instanceof CourierError && e.code === 'CancelledError')) notifyError(e)
      // The file of the key is not there anymore, the menu must let the user locate it
      if (e instanceof CourierError && e.code === 'KeyStoreError') refresh()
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

  async function forgetKeys(project: Project) {
    try {
      await api.unlinkKeys(project.uid)
      refresh()
    } catch (e) {
      notifyError(e)
    }
  }

  function addKey(project: Project, keyName: string) {
    setProjectWithoutKey(undefined)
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

  const alertedProjects = projects.filter((project) => project.keyAlert)
  // The ones that are not encrypted anymore must not go unnoticed
  const encryptedProjects = projects.filter((project) => project.isEncrypted || project.keyAlert)
  const tabProjects = tab === 'encryption' ? encryptedProjects : projects
  const words = search.toLowerCase().split(/\s+/)
  const shownProjects = tabProjects.filter((project) =>
    words.every((word) =>
      `${project.name} ${project.owner} ${project.status} ${project.uid}`.toLowerCase().includes(word),
    ),
  )

  return (
    <Stack h='100%' gap='md'>
      <Tabs value={tab} onChange={(value) => onTabChange(value as ProjectTab)}>
        <Tabs.List>
          <Tabs.Tab value='encryption' leftSection={<IconLock size={16} />}>
            (En)decryption
          </Tabs.Tab>
          <Tabs.Tab value='transfer' leftSection={<IconSend size={16} />}>
            Transfer
          </Tabs.Tab>
        </Tabs.List>
      </Tabs>
      {alertedProjects.length > 0 && (
        <Alert type='error' title='The key of a project changed'>
          <Stack gap='xs'>
            {alertedProjects.map((project) => (
              <Text key={project.uid}>{project.keyAlert}</Text>
            ))}
            <Text>
              If you made the change yourself, tell the application in the menu of the project: locate its new private
              key or, if it does not use your keys anymore, “Forget its previous key”.
            </Text>
          </Stack>
        </Alert>
      )}
      {tab === 'encryption' && !encryptedProjects.length ? (
        <EncryptionIntro onEncrypt={() => setEncryption({})} onRefresh={load} />
      ) : (
        <>
          <Group wrap='nowrap'>
            <TextInput
              placeholder='Search'
              aria-label='Search for a project'
              leftSection={<IconSearch size={16} />}
              value={search}
              onChange={(event) => setSearch(event.currentTarget.value)}
              w={280}
            />
            <Text size='sm' c='gray.2' flex={1}>
              {DESCRIPTIONS[tab]}
            </Text>
            <Group gap='xs' wrap='nowrap'>
              <Button variant='transparent' leftSection={<IconRefresh size={16} />} onClick={load}>
                Refresh
              </Button>
              {tab === 'encryption' && (
                <Tooltip label='Encrypt a project'>
                  <ActionIcon aria-label='Encrypt a project' onClick={() => setEncryption({})}>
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
                    hasSendButton={tab === 'transfer'}
                    isRunning={runningUids.includes(project.uid)}
                    isCancelling={cancellingUids.includes(project.uid)}
                    progress={progresses[project.uid]}
                    pause={pauses[project.uid]}
                    onAddKey={() => setProjectWithoutKey(project)}
                    onCancel={() => cancel(project.uid)}
                    onEncrypt={() => setEncryption({ project })}
                    onForgetKeys={() => forgetKeys(project)}
                    onOpenFolder={() => api.openFolder(project.uid).catch(notifyError)}
                    onPull={() => pull(project)}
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
      {projectWithoutKey && (
        <KeyModal
          project={projectWithoutKey}
          onAdded={(keyName) => addKey(projectWithoutKey, keyName)}
          onClose={() => setProjectWithoutKey(undefined)}
        />
      )}
      {encryption && (
        <EncryptModal
          project={encryption.project}
          projects={projects.filter((project) => !getEncryptRefusal(project))}
          onClose={() => setEncryption(undefined)}
          onEncrypted={() => {
            setEncryption(undefined)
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
