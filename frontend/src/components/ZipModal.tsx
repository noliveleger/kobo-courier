import { Alert, Checkbox, List } from '@mantine/core'
import { useState } from 'react'
import type { Project } from '../api'
import { plural } from '../plural'
import { useTransfer } from '../useTransfer'
import { FilePicker } from './FilePicker'
import { TransferModal } from './TransferModal'

interface ZipModalProps {
  accountName: string
  /** The project that receives the submissions. */
  project: Project
  onClose: () => void
  /** Called once something was uploaded. */
  onPushed: () => void
}

/** Uploads to a project the data that Enketo exported to a ZIP file. */
export function ZipModal({ accountName, project, onClose, onPushed }: ZipModalProps) {
  const [path, setPath] = useState('')
  const transfer = useTransfer(path || undefined, accountName, project.uid)
  const { plan, options, isSending } = transfer
  const count = plan ? plan.submissionsCount + (options.canSendDrafts ? plan.draftsCount : 0) : 0

  return (
    <TransferModal
      title={`Upload a ZIP file to ${project.name}`}
      operation='Upload'
      accountName={accountName}
      transfer={transfer}
      sendLabel={count > 0 ? `Upload ${plural(count, 'submission')}` : 'Upload'}
      canSend={count > 0}
      onClose={onClose}
      onSend={() => transfer.send().then(onPushed)}
    >
      <FilePicker kind='export' label='ZIP file exported by Enketo' path={path} onChange={setPath} />
      {plan && (
        <>
          {plan.otherFormIds.length > 0 && (
            <Alert type='warning'>
              This file seems to come from another project ({plan.otherFormIds.join(', ')}). Check that this is the
              right project: only the submissions that name a version of the form that it does not have will be refused.
            </Alert>
          )}
          <List>
            <List.Item>{plural(count, 'submission')} to upload</List.Item>
            {plan.isEncrypted && <List.Item>Encrypted on this computer before they are uploaded</List.Item>}
          </List>
          {plan.lostCount > 0 && (
            <Alert type='warning'>
              {plural(plan.lostCount, 'submission')} missing from the file, although Enketo lists them. They may still
              be in the browser.
            </Alert>
          )}
          {plan.draftsCount > 0 && (
            <Checkbox
              label={`Also upload ${plural(plan.draftsCount, 'draft')}`}
              description='They may be incomplete, and hold data of hidden questions'
              checked={Boolean(options.canSendDrafts)}
              disabled={isSending}
              onChange={(event) => transfer.setOption('canSendDrafts', event.currentTarget.checked)}
            />
          )}
        </>
      )}
    </TransferModal>
  )
}
