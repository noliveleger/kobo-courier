import { Button, Group, Modal, Stack, Text } from '@mantine/core'
import type { Project } from '../api'

interface KeyAlertModalProps {
  /** A project whose form is not encrypted with the registered keys anymore. */
  project: Project
  onChooseKey: () => void
  onClose: () => void
  onDownload: () => void
  onIgnore: () => void
}

/** Asks what to do before the download of a project whose key changed. */
export function KeyAlertModal({ project, onChooseKey, onClose, onDownload, onIgnore }: KeyAlertModalProps) {
  return (
    <Modal
      opened
      onClose={onClose}
      title={project.isEncrypted ? 'The key of this project has changed' : 'This project is not encrypted anymore'}
      size='lg'
    >
      <Stack gap='md'>
        <Text>{project.keyAlert}.</Text>
        <Group justify='flex-end'>
          {project.isEncrypted ? (
            <>
              <Button variant='light' onClick={onDownload}>
                Download without it
              </Button>
              <Button onClick={onChooseKey}>Choose the new key…</Button>
            </>
          ) : (
            <>
              <Button variant='light' onClick={onIgnore}>
                I know, stop warning me
              </Button>
              <Button onClick={onDownload}>Download anyway</Button>
            </>
          )}
        </Group>
      </Stack>
    </Modal>
  )
}
