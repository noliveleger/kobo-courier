import { Alert, Button, Center, Group, Loader, Modal, ScrollArea, Stack, Table, Text, TextInput } from '@mantine/core'
import { IconLock, IconRefresh, IconSearch } from '@tabler/icons-react'
import { useCallback, useEffect, useState } from 'react'
import { type Account, CourierError, type Project, type Progress as PullProgress, api, listen } from '../api'
import { notifyError, notifyKeyAlert, notifySuccess } from '../notify'
import { plural } from '../plural'
import { EncryptModal } from './EncryptModal'
import { KeyModal } from './KeyModal'
import { ProjectRow } from './ProjectRow'
import { PushModal } from './PushModal'
import { ZipModal } from './ZipModal'

interface ProjectListProps {
  accounts: Account[]
  currentAccount: Account
}

export function ProjectList({ accounts, currentAccount }: ProjectListProps) {
  const [projects, setProjects] = useState<Project[]>()
  const [error, setError] = useState<string>()
  const [search, setSearch] = useState('')
  const [runningUids, setRunningUids] = useState<string[]>([])
  const [cancellingUids, setCancellingUids] = useState<string[]>([])
  const [progresses, setProgresses] = useState<Record<string, PullProgress | undefined>>({})
  const [pauses, setPauses] = useState<Record<string, number>>({})
  const [projectWithoutKey, setProjectWithoutKey] = useState<Project>()
  // Without a project, it asks for an XLSForm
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
      const { report, isCancelled, isComplete, newVersionsCount, supplementsCount, keyAlert, ...counts } =
        await api.pull(project.uid, project.isEncrypted)
      update(project.uid, { ...counts, keyAlert })
      if (keyAlert) notifyKeyAlert(project.name, keyAlert)
      if (isCancelled) {
        notifySuccess(
          `${project.name}: cancelled`,
          `${plural(counts.downloadedCount, 'submission')} on this computer. The next download carries on from there`,
        )
      } else if (isComplete) {
        const news = [`${counts.downloadedCount.toLocaleString()} submissions up to date`]
        // All of them are new the first time
        if (project.downloadedCount > 0 && newVersionsCount > 0) news.push('New version of the form')
        if (supplementsCount > 0) news.push(`Transcripts, translations or analysis downloaded for ${supplementsCount}`)
        notifySuccess(project.name, news.join('. '))
      } else setReport({ name: project.name, text: report })
    } catch (e) {
      if (e instanceof CourierError && e.code === 'MissingKeyError') setProjectWithoutKey(project)
      else if (!(e instanceof CourierError && e.code === 'CancelledError')) notifyError(e)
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

  function addKey(project: Project) {
    setProjectWithoutKey(undefined)
    update(project.uid, { hasKey: true })
    pull({ ...project, hasKey: true })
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
  const words = search.toLowerCase().split(/\s+/)
  const shownProjects = projects.filter((project) =>
    words.every((word) =>
      `${project.name} ${project.owner} ${project.status} ${project.uid}`.toLowerCase().includes(word),
    ),
  )

  return (
    <Stack h='100%' gap='md'>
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
          <Button leftSection={<IconLock size={16} />} onClick={() => setEncryption({})}>
            New encrypted project
          </Button>
        </Group>
      </Group>
      {alertedProjects.length > 0 && (
        <Alert type='error' title='The key of a project changed'>
          <Stack gap='xs'>
            {alertedProjects.map((project) => (
              <Text key={project.uid}>{project.keyAlert}</Text>
            ))}
            <Text>
              If you made the change yourself, tell the application in the menu of the project: choose its new private
              key or, if it does not use your keys anymore, “Forget its previous key”.
            </Text>
          </Stack>
        </Alert>
      )}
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
            <Text c='gray.3'>{projects.length ? 'No project has this name' : 'No project yet'}</Text>
          </Center>
        )}
      </ScrollArea>
      {projectWithoutKey && (
        <KeyModal
          project={projectWithoutKey}
          onAdded={() => addKey(projectWithoutKey)}
          onClose={() => setProjectWithoutKey(undefined)}
        />
      )}
      {encryption && (
        <EncryptModal
          project={encryption.project}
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
