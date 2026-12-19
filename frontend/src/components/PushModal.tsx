import { Alert, Checkbox, Radio, Select, Stack, TextInput } from '@mantine/core'
import { useEffect, useState } from 'react'
import { type Account, type Project, type Target, api } from '../api'
import { plural } from '../plural'
import { useTransfer } from '../useTransfer'
import { TransferModal } from './TransferModal'

interface PushModalProps {
  accounts: Account[]
  currentAccount: Account
  /** The downloaded project to upload. */
  project: Project
  onClose: () => void
  /** Called once something was uploaded. */
  onPushed: () => void
}

/** Uploads the submissions of a project to another one. */
export function PushModal({ accounts, currentAccount, project, onClose, onPushed }: PushModalProps) {
  const [accountName, setAccountName] = useState(currentAccount.name)
  const [targets, setTargets] = useState<Target[]>()
  const [hasOtherTarget, setHasOtherTarget] = useState(false)
  const [targetUid, setTargetUid] = useState<string | null>(null)
  const [name, setName] = useState(project.name)
  const isReady = !hasOtherTarget || Boolean(targetUid)
  const transfer = useTransfer(isReady ? project.uid : undefined, accountName, hasOtherTarget ? targetUid : null, {
    canSendSupplements: currentAccount.sendsSupplements,
  })
  const { plan, options, isSending, setError } = transfer
  const supplementsWarning = 'It is slower, and the automatic ones become manual'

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

  return (
    <TransferModal
      title={`Upload the submissions of ${project.name}`}
      accountName={accountName}
      transfer={transfer}
      onClose={onClose}
      onSend={() => transfer.send(name).then(onPushed)}
    >
      <Select
        label='To the account'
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
        label='To the project'
        value={hasOtherTarget ? 'other' : 'new'}
        onChange={(value) => setHasOtherTarget(value === 'other')}
      >
        <Stack gap='xs' mt='xs'>
          <Radio value='new' label='A new project, with the same form' disabled={isSending} />
          <Radio value='other' label='Another project' disabled={isSending} />
        </Stack>
      </Radio.Group>
      {hasOtherTarget ? (
        <Select
          label='Project'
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
          label='Name of the new project'
          value={name}
          onChange={(event) => setName(event.currentTarget.value)}
          disabled={isSending}
        />
      )}
      {!hasOtherTarget && copyNames.length > 0 && (
        <Alert type='warning'>
          This project was already copied there ({copyNames.join(', ')}). To update a copy instead of creating another
          one, choose it under “Another project”.
        </Alert>
      )}
      <Checkbox
        label='Also upload transcripts, translations and qualitative analysis'
        description={
          plan?.supplementsRefusal
            ? `None will be uploaded: ${plan.supplementsRefusal}`
            : plan
              ? `Those of ${plural(plan.supplementsCount, 'submission')}. ${supplementsWarning}`
              : supplementsWarning
        }
        checked={Boolean(options.canSendSupplements) && !plan?.supplementsRefusal}
        disabled={isSending || Boolean(plan?.supplementsRefusal)}
        onChange={(event) => transfer.setOption('canSendSupplements', event.currentTarget.checked)}
      />
    </TransferModal>
  )
}
