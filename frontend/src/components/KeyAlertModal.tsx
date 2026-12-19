import { Button, Group, Modal, Stack, Text } from '@mantine/core'
import type { Project } from '../api'

interface KeyAlertModalProps {
  /** A project whose form is not encrypted with the registered keys anymore. */
  project: Project
  /** What the user asked for. */
  action: 'Copy' | 'Download'
  onChooseKey: () => void
  onClose: () => void
  /** Do it all the same. */
  onContinue: () => void
  onIgnore: () => void
}

/** Asks what to do before the download or the copy of a project whose key changed. */
export function KeyAlertModal({ project, action, onChooseKey, onClose, onContinue, onIgnore }: KeyAlertModalProps) {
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
              <Button variant='light' onClick={onContinue}>
                {action} without it
              </Button>
              <Button onClick={onChooseKey}>Choose the new key…</Button>
            </>
          ) : (
            <>
              <Button variant='light' onClick={onIgnore}>
                I know, stop warning me
              </Button>
              <Button onClick={onContinue}>{action} anyway</Button>
            </>
          )}
        </Group>
      </Stack>
    </Modal>
  )
}
