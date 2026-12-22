import { Alert, Checkbox, Group, Radio, Select, Text, TextInput } from '@mantine/core'
import { useEffect, useState } from 'react'
import { type Account, type CourierError, type Project, type PullResult, type Target, api } from '../api'
import { useTransfer } from '../useTransfer'
import { PullSummary } from './PullSummary'
import { TransferModal } from './TransferModal'

interface CopyModalProps {
  accounts: Account[]
  currentAccount: Account
  project: Project
  onClose: () => void
  /** Called once something was sent. */
  onCopied: () => void
  /** The user has to know that the key of the project changed, then `resume` goes on. */
  onKeyAlert: (resume: () => void) => void
  /** The private key is needed, then `resume` goes on. `reason` is why the known one cannot be used, if so. */
  onKeyNeeded: (resume: () => void, reason?: string) => void
  /** Called once the copy on this computer changed. */
  onUpdated: (changes: Partial<Project>) => void
}

/** Copies the submissions of a project to another one, of this account or of another. */
export function CopyModal({
  accounts,
  currentAccount,
  project,
  onClose,
  onCopied,
  onKeyAlert,
  onKeyNeeded,
  onUpdated,
}: CopyModalProps) {
  const isDownloaded = project.downloadedCount > 0
  const [accountName, setAccountName] = useState(currentAccount.name)
  const [targets, setTargets] = useState<Target[]>()
  const [isExisting, setIsExisting] = useState(false)
  const [targetUid, setTargetUid] = useState<string | null>(null)
  // As long as the user did not write one
  const [writtenName, setWrittenName] = useState<string>()
  // Beside the project itself, the same name would look like the same project
  const name = writtenName ?? (accountName === currentAccount.name ? `${project.name} (copy)` : project.name)
  // Why the copy on this computer is not up to date, if it could not be updated
  const [problem, setProblem] = useState<string | PullResult>()
  // Without a copy on this computer, there is nothing to tell before the download
  const [wasDownloaded] = useState(isDownloaded)
  // Not known as long as the server did not answer. An encrypted project never has any
  const [hasSupplements, setHasSupplements] = useState<boolean | undefined>(project.isEncrypted ? false : undefined)
  const hasTarget = !isExisting || Boolean(targetUid)
  const transfer = useTransfer(project.uid, accountName, isExisting ? targetUid : null, {
    canPlan: hasTarget && wasDownloaded,
  })
  const { plan, options, isSending, setError } = transfer

  useEffect(() => {
    if (project.isEncrypted) return
    // If it cannot be known, the user can still ask for them
    api.hasSupplements(project.uid).then(setHasSupplements, () => setHasSupplements(true))
  }, [project.isEncrypted, project.uid])

  useEffect(() => {
    let isObsolete = false
    setTargets(undefined)
    setTargetUid(null)
    api.getTargets(accountName, project.uid).then(
      (newTargets) => !isObsolete && setTargets(newTargets),
      (e) => !isObsolete && setError(e.message),
    )
    return () => {
      isObsolete = true
    }
  }, [accountName, project.uid, setError])

  const copyNames = plan?.copyUids.map((uid) => targets?.find((item) => item.uid === uid)?.name ?? uid) ?? []
  // Nothing to send yet is not a reason: the update may bring some
  const supplementsRefusal = plan && (plan.isEncrypted || plan.supplementsCount > 0) && plan.supplementsRefusal

  function copy({ isAlertKnown = false, skipsUpdate = false } = {}) {
    if (project.keyAlert && !isAlertKnown) {
      onKeyAlert(() => copy({ isAlertKnown: true }))
      return
    }
    setProblem(undefined)
    transfer.send(name, () => prepare(skipsUpdate)).then(onCopied)
  }

  /** Tells whether everything is ready to be sent. */
  async function prepare(skipsUpdate: boolean) {
    if (!skipsUpdate && !(await updateLocalCopy())) return false
    const newPlan = await transfer.loadPlan()
    return !newPlan.losesEncryption || Boolean(options.canSendDecrypted)
  }

  /** Tells whether the copy on this computer has everything. */
  async function updateLocalCopy() {
    try {
      const result = await api.pull(project.uid)
      const { isCancelled, isComplete, downloadedCount, pullDate, stillEncryptedCount, keyNames, keyAlert } = result
      onUpdated({ downloadedCount, pullDate, stillEncryptedCount, keyNames, keyAlert })
      if (isComplete || isCancelled) return isComplete
      if (downloadedCount) setProblem(result)
      else setError(result.interruption ?? 'None of the submissions could be downloaded')
    } catch (e) {
      const { code, message } = e as CourierError
      const resume = () => copy({ isAlertKnown: true })
      if (code === 'MissingKeyError') onKeyNeeded(resume)
      else if (code === 'MissingKeyFileError') onKeyNeeded(resume, message)
      else if (isDownloaded && code !== 'CancelledError') setProblem(message)
      else throw e
    }
    return false
  }

  return (
    <TransferModal
      title={`Copy ${project.name} to…`}
      operation='Copy'
      accountName={accountName}
      transfer={transfer}
      sendLabel={problem ? 'Copy what is here anyway' : 'Copy'}
      canSend={hasTarget}
      onClose={onClose}
      onSend={() => copy({ isAlertKnown: Boolean(problem), skipsUpdate: Boolean(problem) })}
    >
      <Text>The copy on this computer is updated first, and stays there.</Text>
      <Select
        label='Account'
        searchable={false}
        value={accountName}
        onChange={(value) => value && setAccountName(value)}
        disabled={isSending}
        data={accounts.map((item) => ({
          value: item.name,
          label: `${item.name} (${item.username}, ${new URL(item.kpiUrl).host})`,
        }))}
      />
      <Radio.Group
        label='Project'
        value={isExisting ? 'existing' : 'new'}
        onChange={(value) => setIsExisting(value === 'existing')}
      >
        <Group gap='xl' mt='xs'>
          <Radio value='new' label='A new project' disabled={isSending} />
          <Radio value='existing' label='An existing project' disabled={isSending} />
        </Group>
      </Radio.Group>
      {isExisting ? (
        <Select
          aria-label='Existing project'
          description='New submissions are added, edited ones are updated, and nothing is deleted. Both forms must have the same questions and choices'
          inputWrapperOrder={['label', 'input', 'description', 'error']}
          placeholder={targets ? 'Choose a project' : 'Loading…'}
          value={targetUid}
          onChange={setTargetUid}
          disabled={!targets || isSending}
          data={
            targets?.map((item) => ({
              value: item.uid,
              label: `${item.name} (${item.refusal ?? item.uid})`,
              disabled: Boolean(item.refusal),
            })) ?? []
          }
        />
      ) : (
        <TextInput
          aria-label='Name of the new project'
          value={name}
          onChange={(event) => setWrittenName(event.currentTarget.value)}
          disabled={isSending}
        />
      )}
      {!isExisting && copyNames.length > 0 && (
        <Alert type='warning'>
          This project was already copied there ({copyNames.join(', ')}). To update a copy instead of creating another
          one, choose it under “An existing project”.
        </Alert>
      )}
      {hasSupplements !== false && (
        <Checkbox
          label='Copy transcripts, translations and qualitative analysis'
          description={
            supplementsRefusal
              ? `Not possible: ${supplementsRefusal}`
              : hasSupplements
                ? 'It is slower, and the automatic ones become manual'
                : 'Checking whether the project has any…'
          }
          checked={Boolean(options.canSendSupplements) && !supplementsRefusal}
          disabled={isSending || !hasSupplements || Boolean(supplementsRefusal)}
          onChange={(event) => transfer.setOption('canSendSupplements', event.currentTarget.checked)}
        />
      )}
      {problem && (
        <Alert type='warning'>
          <Text fw={500} mb='xs'>
            The copy on this computer could not be fully updated
          </Text>
          {typeof problem === 'string' ? (
            <Text style={{ overflowWrap: 'anywhere' }}>{problem}</Text>
          ) : (
            <PullSummary result={problem} />
          )}
        </Alert>
      )}
    </TransferModal>
  )
}
