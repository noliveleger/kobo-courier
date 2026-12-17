import { Modal, Stack, Text } from '@mantine/core'
import { type Project, api } from '../api'
import { OwnKeyForm } from './KeyForms'

interface KeyModalProps {
  project: Project
  onAdded: () => void
  onClose: () => void
}

/** Asks where the private key of a project is. */
export function KeyModal({ project, onAdded, onClose }: KeyModalProps) {
  return (
    <Modal opened onClose={onClose} title='Private key of the project'>
      <Stack gap='md'>
        <Text>
          The data of <b>{project.name}</b> is encrypted. Choose the file of its private key: it stays where it is, and
          is never sent.
        </Text>
        <OwnKeyForm
          register={(path, name, passphrase, isSaved) => api.addKey(project.uid, path, name, passphrase, isSaved)}
          onAdded={onAdded}
        />
      </Stack>
    </Modal>
  )
}
