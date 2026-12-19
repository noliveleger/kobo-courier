import { ActionIcon, Box, Button, Group, Menu, Pill, Progress, Table, Text, Tooltip } from '@mantine/core'
import {
  IconAlertTriangle,
  IconDots,
  IconDownload,
  IconFileZip,
  IconFolder,
  IconKey,
  IconLock,
  IconUpload,
  IconX,
} from '@tabler/icons-react'
import type { Project, Progress as PullProgress } from '../api'
import { KOBO_Z_INDEX } from '../theme/zIndex'
import type { ProjectTab } from './ProjectList'
import { StatusBadge } from './StatusBadge'

interface ProjectRowProps {
  project: Project
  /** The actions are the ones of this tab. */
  tab: ProjectTab
  isRunning: boolean
  isCancelling: boolean
  progress?: PullProgress
  /** Seconds left before a busy server is asked again. */
  pause?: number
  onCancel: () => void
  onOpenFolder: () => void
  onPull: () => void
  onPush: () => void
  onSubmitZip: () => void
}

const STEPS = { download: 'Downloading', decrypt: 'Decrypting', upload: 'Uploading' }
// Download, Update and Cancel take the same place, so that nothing moves in the row
const ACTION_WIDTH = 120
const NOT_DOWNLOADED = 'Nothing is downloaded yet'

export function ProjectRow({ project, tab, isRunning, isCancelling, progress, pause, ...actions }: ProjectRowProps) {
  const isDownloaded = project.downloadedCount > 0
  // The question about its key comes with the download, even if there is nothing to download
  const isEmpty = project.submissionsCount === 0 && !isDownloaded && !project.keyAlert
  const downloadRefusal = project.pullRefusal
    ? `Cannot be downloaded: ${project.pullRefusal}`
    : isEmpty && 'It has no submissions yet'

  return (
    <Table.Tr>
      <Table.Td>
        <Group gap='xs' wrap='nowrap'>
          <Text fw={500}>{project.name}</Text>
          {project.keyAlert ? (
            <Tooltip label={project.isEncrypted ? 'Its key has changed' : 'Not encrypted anymore'}>
              <IconAlertTriangle size={18} color='var(--mantine-color-red-6)' />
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
            <Tooltip label={downloadRefusal} disabled={!downloadRefusal}>
              {/* A disabled button does not tell that the mouse is over it */}
              <Box>
                <Button
                  variant='light'
                  size='sm'
                  w={ACTION_WIDTH}
                  leftSection={<IconDownload size={16} />}
                  disabled={Boolean(downloadRefusal)}
                  onClick={actions.onPull}
                >
                  {isDownloaded ? 'Update' : 'Download'}
                </Button>
              </Box>
            </Tooltip>
          )}
          {tab === 'encryption' ? (
            <Tooltip label={isDownloaded ? 'Open the folder' : NOT_DOWNLOADED}>
              <Box>
                <ActionIcon
                  variant='transparent'
                  aria-label={`Open the folder of ${project.name}`}
                  disabled={!isDownloaded}
                  onClick={actions.onOpenFolder}
                >
                  <IconFolder size={18} />
                </ActionIcon>
              </Box>
            </Tooltip>
          ) : (
            <>
              <Tooltip label={NOT_DOWNLOADED} disabled={isDownloaded}>
                <Box>
                  <Button
                    variant='light'
                    size='sm'
                    leftSection={<IconUpload size={16} />}
                    disabled={!isDownloaded || isRunning}
                    onClick={actions.onPush}
                  >
                    Upload…
                  </Button>
                </Box>
              </Tooltip>
              <Menu position='bottom-end'>
                <Menu.Target>
                  <ActionIcon
                    variant='transparent'
                    aria-label={`Other actions on ${project.name}`}
                    disabled={isRunning}
                  >
                    <IconDots size={18} />
                  </ActionIcon>
                </Menu.Target>
                <Menu.Dropdown>
                  <ActionItem
                    icon={IconFolder}
                    refusal={isDownloaded ? null : NOT_DOWNLOADED}
                    onClick={actions.onOpenFolder}
                  >
                    Open the folder
                  </ActionItem>
                  <ActionItem
                    icon={IconFileZip}
                    refusal={project.pushRefusal && `Not possible: ${project.pushRefusal}`}
                    onClick={actions.onSubmitZip}
                  >
                    Upload a ZIP file…
                  </ActionItem>
                </Menu.Dropdown>
              </Menu>
            </>
          )}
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
    <Tooltip label={refusal} disabled={!refusal} position='left' zIndex={KOBO_Z_INDEX.dropdownTooltip}>
      {/* A disabled item does not tell that the mouse is over it */}
      <Box>
        <Menu.Item leftSection={<Icon size={16} />} disabled={Boolean(refusal)} onClick={onClick}>
          {children}
        </Menu.Item>
      </Box>
    </Tooltip>
  )
}
