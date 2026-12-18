import { ActionIcon, Box, Button, Group, Menu, Pill, Progress, Table, Text, Tooltip } from '@mantine/core'
import {
  IconAlertTriangle,
  IconDots,
  IconDownload,
  IconFileZip,
  IconFolder,
  IconKey,
  IconKeyOff,
  IconLock,
  IconSend,
  IconX,
} from '@tabler/icons-react'
import type { Project, Progress as PullProgress } from '../api'
import { getEncryptRefusal, getKeyRefusal } from '../refusals'
import { StatusBadge } from './StatusBadge'

interface ProjectRowProps {
  project: Project
  /** Shows the button that sends the submissions, which is always in the menu. */
  hasSendButton: boolean
  isRunning: boolean
  isCancelling: boolean
  progress?: PullProgress
  /** Seconds left before a busy server is asked again. */
  pause?: number
  onAddKey: () => void
  onCancel: () => void
  onEncrypt: () => void
  onForgetKeys: () => void
  onOpenFolder: () => void
  onPull: () => void
  onPush: () => void
  onSubmitZip: () => void
}

const STEPS = { download: 'Downloading', decrypt: 'Decrypting', send: 'Sending' }
// Download, Update and Cancel take the same place, so that nothing moves in the row
const ACTION_WIDTH = 120

export function ProjectRow({
  project,
  hasSendButton,
  isRunning,
  isCancelling,
  progress,
  pause,
  ...actions
}: ProjectRowProps) {
  const isDownloaded = project.downloadedCount > 0
  const downloadRefusal = isDownloaded ? null : 'nothing is downloaded yet'

  return (
    <Table.Tr>
      <Table.Td>
        <Group gap='xs' wrap='nowrap'>
          <Text fw={500}>{project.name}</Text>
          {project.keyAlert ? (
            <Tooltip label={project.keyAlert} multiline w={360}>
              <IconAlertTriangle size={16} color='var(--mantine-color-red-6)' aria-label='Its key changed' />
            </Tooltip>
          ) : (
            project.isEncrypted && (
              <Tooltip
                label={
                  project.keyNames.length
                    ? `Encrypted, its private key is ${project.keyNames.join(', ')}`
                    : 'Encrypted, its private key is not known'
                }
              >
                {project.keyNames.length ? <IconKey size={16} /> : <IconLock size={16} />}
              </Tooltip>
            )
          )}
        </Group>
        <Text size='xs' c='gray.2'>
          {project.owner}
        </Text>
      </Table.Td>
      <Table.Td>
        <StatusBadge status={project.status} />
      </Table.Td>
      <Table.Td ta='right'>
        {project.submissionsCount === null ? (
          <Tooltip label='This account is not allowed to see all the submissions'>
            <Text span c='gray.4'>
              —
            </Text>
          </Tooltip>
        ) : (
          project.submissionsCount.toLocaleString()
        )}
      </Table.Td>
      <Table.Td miw={220}>
        {isRunning ? (
          <>
            <Text size='xs'>
              {isCancelling
                ? 'Cancelling…'
                : pause
                  ? `Server is busy, trying again in ${pause} s`
                  : progress
                    ? `${STEPS[progress.step]}: ${progress.done.toLocaleString()} of ${progress.total.toLocaleString()}`
                    : 'Connecting…'}
            </Text>
            <Progress value={progress?.total ? (100 * progress.done) / progress.total : 0} mt={4} bg='gray.6' />
          </>
        ) : (
          <Group gap='xs'>
            <Text c={isDownloaded ? undefined : 'gray.4'}>
              {isDownloaded ? project.downloadedCount.toLocaleString() : 'Not yet'}
            </Text>
            {project.stillEncryptedCount > 0 && (
              <Pill variant='amber-light'>{project.stillEncryptedCount.toLocaleString()} encrypted</Pill>
            )}
          </Group>
        )}
      </Table.Td>
      <Table.Td>
        <Group gap='xs' justify='flex-end' wrap='nowrap'>
          {isRunning ? (
            <Button
              variant='light'
              size='sm'
              w={ACTION_WIDTH}
              leftSection={<IconX size={16} />}
              disabled={isCancelling}
              onClick={actions.onCancel}
            >
              Cancel
            </Button>
          ) : (
            <Tooltip label={`Cannot be downloaded: ${project.pullRefusal}`} disabled={!project.pullRefusal}>
              {/* A disabled button does not tell that the mouse is over it */}
              <Box>
                <Button
                  variant='light'
                  size='sm'
                  w={ACTION_WIDTH}
                  leftSection={<IconDownload size={16} />}
                  disabled={Boolean(project.pullRefusal)}
                  onClick={actions.onPull}
                >
                  {isDownloaded ? 'Update' : 'Download'}
                </Button>
              </Box>
            </Tooltip>
          )}
          {hasSendButton && (
            <Tooltip label={`Cannot be sent: ${downloadRefusal}`} disabled={isDownloaded}>
              <Box>
                <Button
                  variant='light'
                  size='sm'
                  leftSection={<IconSend size={16} />}
                  disabled={!isDownloaded || isRunning}
                  onClick={actions.onPush}
                >
                  Send…
                </Button>
              </Box>
            </Tooltip>
          )}
          {/* On the side, it moves up as much as needed to fit in a small window */}
          <Menu position='left-start' width={320}>
            <Menu.Target>
              <ActionIcon variant='transparent' aria-label={`Other actions on ${project.name}`} disabled={isRunning}>
                <IconDots size={18} />
              </ActionIcon>
            </Menu.Target>
            <Menu.Dropdown>
              <ActionItem icon={IconFolder} refusal={downloadRefusal} onClick={actions.onOpenFolder}>
                Open the folder
              </ActionItem>
              <Menu.Divider />
              <Menu.Label>Encryption</Menu.Label>
              <ActionItem icon={IconLock} refusal={getEncryptRefusal(project)} onClick={actions.onEncrypt}>
                Encrypt the data…
              </ActionItem>
              <ActionItem icon={IconKey} refusal={getKeyRefusal(project)} onClick={actions.onAddKey}>
                Locate the private key…
              </ActionItem>
              <ActionItem
                icon={IconKeyOff}
                refusal={project.keyAlert ? null : 'its key did not change'}
                onClick={actions.onForgetKeys}
              >
                Forget its previous key
              </ActionItem>
              <Menu.Divider />
              <Menu.Label>Transfer</Menu.Label>
              <ActionItem icon={IconSend} refusal={downloadRefusal} onClick={actions.onPush}>
                Send to another project…
              </ActionItem>
              <ActionItem icon={IconFileZip} refusal={project.pushRefusal} onClick={actions.onSubmitZip}>
                Submit data from ZIP…
              </ActionItem>
            </Menu.Dropdown>
          </Menu>
        </Group>
      </Table.Td>
    </Table.Tr>
  )
}

interface ActionItemProps {
  icon: typeof IconLock
  /** Why it cannot be done, if so: it is shown all the same, so that everybody knows that it exists. */
  refusal: string | null
  children: string
  onClick: () => void
}

function ActionItem({ icon: Icon, refusal, children, onClick }: ActionItemProps) {
  return (
    <Menu.Item leftSection={<Icon size={16} />} disabled={Boolean(refusal)} onClick={onClick}>
      {children}
      {refusal && <Text size='xs'>Not possible: {refusal}</Text>}
    </Menu.Item>
  )
}
