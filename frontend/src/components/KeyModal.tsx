import { Alert, Modal, Stack, Text } from '@mantine/core'
import { type Project, api } from '../api'
import { OwnKeyForm } from './KeyForms'

interface KeyModalProps {
  project: Project
  /** Why the key that is already known cannot be used, if there is one. */
  reason?: string
  /** The key of the project changed: the previous one is refused. */
  isNewKey?: boolean
  onAdded: (keyName: string) => void
  onClose: () => void
}

/** Asks where the private key of a project is. */
export function KeyModal({ project, reason, isNewKey = false, onAdded, onClose }: KeyModalProps) {
  return (
    <Modal opened onClose={onClose} title='Private key of the project'>
      <Stack gap='md'>
        {reason && <Alert type='warning'>{reason}</Alert>}
        <Text>
          The data of <b>{project.name}</b> is encrypted. Choose the file of its {isNewKey && 'new '}private key: it
          stays where it is, and is never sent.
        </Text>
        <Text>This does not change the key of the project: the file of any other key is refused.</Text>
        <OwnKeyForm
          register={(path, name, passphrase, isSaved) =>
            api.addKey(project.uid, path, name, passphrase, isSaved, isNewKey)
          }
          onAdded={onAdded}
        />
      </Stack>
    </Modal>
  )
}
