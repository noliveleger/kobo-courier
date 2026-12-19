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
import { IconKey, IconLock, IconPlus, IconRefresh, IconSearch, IconSend } from '@tabler/icons-react'
import { useCallback, useEffect, useState } from 'react'
import { type Account, CourierError, type Project, type Progress as PullProgress, api, listen } from '../api'
import { notifyError, notifyKeyAlert, notifySuccess } from '../notify'
import { plural } from '../plural'
import { CopyModal } from './CopyModal'
import { EncryptModal } from './EncryptModal'
import { KeyAlertModal } from './KeyAlertModal'
import { KeyModal } from './KeyModal'
import { KeysModal } from './KeysModal'
import { ProjectRow } from './ProjectRow'
import { ZipModal } from './ZipModal'

export type ProjectTab = 'encryption' | 'transfer'

interface ProjectListProps {
  accounts: Account[]
  currentAccount: Account
  tab: ProjectTab
  onTabChange: (tab: ProjectTab) => void
}

export function ProjectList({ accounts, currentAccount, tab, onTabChange }: ProjectListProps) {
  const [projects, setProjects] = useState<Project[]>()
  const [error, setError] = useState<string>()
  const [search, setSearch] = useState('')
  const [runningUids, setRunningUids] = useState<string[]>([])
  const [cancellingUids, setCancellingUids] = useState<string[]>([])
  const [progresses, setProgresses] = useState<Record<string, PullProgress | undefined>>({})
  const [pauses, setPauses] = useState<Record<string, number>>({})
  // The key of the project changed: the user chooses before `resume` goes on
  const [keyAlert, setKeyAlert] = useState<{ project: Project; action: 'Copy' | 'Download'; resume: () => void }>()
  // `reason` is why its key cannot be used, if it is known
  const [keyRequest, setKeyRequest] = useState<{
    project: Project
    reason?: string
    isNewKey?: boolean
    resume: () => void
  }>()
  const [hasKeys, setHasKeys] = useState(false)
  const [isEncrypting, setIsEncrypting] = useState(false)
  const [copiedUid, setCopiedUid] = useState<string>()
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
  useEffect(
    () => listen('progress', (progress) => setProgresses((previous) => ({ ...previous, [progress.uid]: progress }))),
    [],
  )
  useEffect(() => listen('pause', ({ uid, seconds }) => setPauses((previous) => ({ ...previous, [uid]: seconds }))), [])
  useEffect(() => listen('warning', notifyError), [])

  function update(uid: string, changes: Partial<Project>) {
    setProjects((previous) => previous?.map((project) => (project.uid === uid ? { ...project, ...changes } : project)))
  }

  /** Download a project, once the user knows that its key changed, if so. */
  function askThenPull(project: Project) {
    const resume = () => pull(project)
    if (project.keyAlert) setKeyAlert({ project, action: 'Download', resume })
    else resume()
  }

  async function pull(project: Project) {
    // The last one may be about a transfer
    setProgresses((previous) => ({ ...previous, [project.uid]: undefined }))
    setPauses((previous) => ({ ...previous, [project.uid]: 0 }))
    setRunningUids((previous) => [...previous, project.uid])
    try {
      const { report, isCancelled, isComplete, newVersionsCount, supplementsCount, ...changes } = await api.pull(
        project.uid,
      )
      const { downloadedCount } = changes
      update(project.uid, changes)
      // Otherwise, the user was told before the download
      if (changes.keyAlert && !project.keyAlert) notifyKeyAlert(project.name, changes.keyAlert)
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
      const resume = () => pull(project)
      if (code === 'MissingKeyError') setKeyRequest({ project, resume })
      else if (code === 'MissingKeyFileError') setKeyRequest({ project, reason: (e as Error).message, resume })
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
    setKeyAlert(undefined)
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
  const copiedProject = projects.find((project) => project.uid === copiedUid)
  const tabProjects =
    tab === 'encryption'
      ? encryptedProjects
      : // A draft never had submissions, and cannot receive any
        projects.filter((project) => project.status !== 'draft')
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
          <Tabs.Tab value='encryption' leftSection={<IconLock size={16} />}>
            Encryption
          </Tabs.Tab>
          <Tabs.Tab value='transfer' leftSection={<IconSend size={16} />}>
            Transfer
          </Tabs.Tab>
        </Tabs.List>
      </Tabs>
      {tab === 'encryption' && !encryptedProjects.length ? (
        <EncryptionIntro onEncrypt={() => setIsEncrypting(true)} onOpenKeys={() => setHasKeys(true)} onRefresh={load} />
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
            <Group gap='lg'>
              <ListTools onOpenKeys={tab === 'encryption' ? () => setHasKeys(true) : undefined} onRefresh={load} />
              {tab === 'encryption' && (
                <Tooltip label='Encrypt a project'>
                  <ActionIcon aria-label='Encrypt a project' onClick={() => setIsEncrypting(true)}>
                    <IconPlus size={18} />
                  </ActionIcon>
                </Tooltip>
              )}
            </Group>
          </Group>
          {/* The lines go from one edge to the other, without a margin for the scrollbar */}
          <ScrollArea
            flex={1}
            bg='gray.9'
            offsetScrollbars={false}
            style={{ borderRadius: 'var(--mantine-radius-md)' }}
          >
            <Table
              stickyHeader
              verticalSpacing='sm'
              horizontalSpacing='md'
              withRowBorders
              withTableBorder={false}
              style={{ borderBottom: '1px solid var(--table-border-color)' }}
            >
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
                    onPull={() => askThenPull(project)}
                    onCopy={() => setCopiedUid(project.uid)}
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
      {copiedProject && (
        <CopyModal
          accounts={accounts}
          currentAccount={currentAccount}
          project={copiedProject}
          onClose={() => setCopiedUid(undefined)}
          onCopied={refresh}
          onCopyHere={() => {
            setCopiedUid(undefined)
            askThenPull(copiedProject)
          }}
          onKeyAlert={(resume) => setKeyAlert({ project: copiedProject, action: 'Copy', resume })}
          onKeyNeeded={(resume, reason) => setKeyRequest({ project: copiedProject, reason, resume })}
          onUpdated={(changes) => update(copiedProject.uid, changes)}
        />
      )}
      {keyAlert && (
        <KeyAlertModal
          project={keyAlert.project}
          action={keyAlert.action}
          onChooseKey={() => {
            setKeyAlert(undefined)
            setKeyRequest({ project: keyAlert.project, isNewKey: true, resume: keyAlert.resume })
          }}
          onClose={() => setKeyAlert(undefined)}
          onContinue={() => {
            setKeyAlert(undefined)
            keyAlert.resume()
          }}
          onIgnore={() => ignoreKeyAlert(keyAlert.project)}
        />
      )}
      {keyRequest && (
        <KeyModal
          project={keyRequest.project}
          reason={keyRequest.reason}
          isNewKey={keyRequest.isNewKey}
          onAdded={(keyName) => {
            setKeyRequest(undefined)
            update(keyRequest.project.uid, { keyNames: [keyName] })
            keyRequest.resume()
          }}
          onClose={() => setKeyRequest(undefined)}
        />
      )}
      {hasKeys && (
        <KeysModal
          onClose={() => {
            setHasKeys(false)
            // The icons of the projects depend on them
            refresh()
          }}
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

interface EncryptionIntroProps {
  onEncrypt: () => void
  onOpenKeys: () => void
  onRefresh: () => void
}

/** Shown instead of the list, as long as no project is encrypted. */
function EncryptionIntro({ onEncrypt, onOpenKeys, onRefresh }: EncryptionIntroProps) {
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
        <ListTools onOpenKeys={onOpenKeys} onRefresh={onRefresh} />
      </Stack>
    </Center>
  )
}

function ListTools({ onOpenKeys, onRefresh }: { onOpenKeys?: () => void; onRefresh: () => void }) {
  return (
    <Group gap='lg'>
      {onOpenKeys && (
        <Button variant='transparent' px={0} leftSection={<IconKey size={16} />} onClick={onOpenKeys}>
          Private keys
        </Button>
      )}
      <Button variant='transparent' px={0} leftSection={<IconRefresh size={16} />} onClick={onRefresh}>
        Refresh
      </Button>
    </Group>
  )
}
