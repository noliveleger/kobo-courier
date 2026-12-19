import { useState } from 'react'
import type { Project } from '../api'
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

  return (
    <TransferModal
      title={`Upload a ZIP file to ${project.name}`}
      accountName={accountName}
      transfer={transfer}
      onClose={onClose}
      onSend={() => transfer.send().then(onPushed)}
    >
      <FilePicker kind='export' label='ZIP file exported by Enketo' path={path} onChange={setPath} />
    </TransferModal>
  )
}
