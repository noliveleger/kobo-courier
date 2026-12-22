import { Button, Group, Modal, Stack, Text } from '@mantine/core'
import type { Project } from '../api'

interface KeyAlertModalProps {
  /** A project whose form is not encrypted with the registered keys anymore. */
  project: Project
  onChooseKey: () => void
  onClose: () => void
  /** Do it all the same. */
  onContinue: () => void
  onIgnore: () => void
}

/** Asks what to do before a project whose key changed is decrypted or copied. */
export function KeyAlertModal({ project, onChooseKey, onClose, onContinue, onIgnore }: KeyAlertModalProps) {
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
                Continue without it
              </Button>
              <Button onClick={onChooseKey}>Choose the new key…</Button>
            </>
          ) : (
            <>
              <Button variant='light' onClick={onIgnore}>
                I know, stop warning me
              </Button>
              <Button onClick={onContinue}>Continue anyway</Button>
            </>
          )}
        </Group>
      </Stack>
    </Modal>
  )
}
