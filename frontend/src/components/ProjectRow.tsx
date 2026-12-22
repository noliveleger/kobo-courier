import { ActionIcon, Box, Button, Group, Menu, Progress, Table, Text, Tooltip } from '@mantine/core'
import {
  IconAlertTriangle,
  IconCopy,
  IconDots,
  IconDownload,
  IconFileZip,
  IconFolder,
  IconKey,
  IconLock,
  IconLockOpen,
  IconX,
} from '@tabler/icons-react'
import type { Project, Progress as PullProgress } from '../api'
import { concernsEncryption } from '../encryption'
import { describeProgress } from '../progress'
import { KOBO_Z_INDEX } from '../theme/zIndex'
import type { ProjectView } from './ProjectList'
import { StatusIcon } from './StatusIcon'

interface ProjectRowProps {
  project: Project
  /** The list that it is in: they do not show the same things. */
  view: ProjectView
  isRunning: boolean
  isCancelling: boolean
  progress?: PullProgress
  /** Seconds left before a busy server is asked again. */
  pause?: number
  onCancel: () => void
  onOpenFolder: () => void
  onPull: () => void
  onCopy: () => void
  onSubmitZip: () => void
}

// Decrypt, Download and Cancel take the same place, so that nothing moves in the row
const ACTION_WIDTH = 120
const NOT_DOWNLOADED = 'Nothing on this computer yet'

export function ProjectRow({ project, view, isRunning, isCancelling, progress, pause, ...actions }: ProjectRowProps) {
  const isDownloaded = project.downloadedCount > 0
  const pullDate = project.pullDate ? new Date(project.pullDate) : undefined
  // The question about its key comes with the download, even if there is nothing to download
  const isEmpty = project.submissionsCount === 0 && !isDownloaded && !project.keyAlert
  const emptyRefusal = isEmpty ? 'It has no submissions yet' : null
  const isDecryption = concernsEncryption(project)
  const pullRefusal = project.pullRefusal
    ? `Cannot be ${isDecryption ? 'decrypted' : 'downloaded'}: ${project.pullRefusal}`
    : emptyRefusal
  // What is already on this computer can be copied elsewhere
  const copyRefusal = project.pullRefusal && !isDownloaded ? `Cannot be copied: ${project.pullRefusal}` : emptyRefusal

  return (
    <Table.Tr>
      <Table.Td>
        <Group gap='xs' wrap='nowrap'>
          <StatusIcon status={project.status} />
          <Text fw={500}>{project.name}</Text>
          {project.keyAlert ? (
            <Tooltip label={project.isEncrypted ? 'Its key has changed' : 'Not encrypted anymore'}>
              <IconAlertTriangle size={18} color='var(--mantine-color-red-6)' style={{ flexShrink: 0 }} />
            </Tooltip>
          ) : (
            // The other list shows its name, below
            view === 'all' &&
            project.isEncrypted && (
              <Tooltip
                label={
                  project.keyNames.length
                    ? `Encrypted, its private key is ${project.keyNames.join(', ')}`
                    : 'Encrypted, its private key is not known'
                }
              >
                {project.keyNames.length ? (
                  <IconKey size={16} style={{ flexShrink: 0 }} />
                ) : (
                  <IconLock size={16} style={{ flexShrink: 0 }} />
                )}
              </Tooltip>
            )
          )}
        </Group>
        {/* Under the name, not under the icon */}
        <Text size='xs' c='gray.2' pl='calc(18px + var(--mantine-spacing-xs))'>
          {project.owner}
        </Text>
        {view === 'encrypted' && (
          <Group gap={4} wrap='nowrap' pt={4} pl='calc(18px + var(--mantine-spacing-xs))'>
            <IconKey size={12} color='var(--mantine-color-gray-3)' style={{ flexShrink: 0 }} />
            <Text c='gray.3' fz={11} lh={1.3} style={{ overflowWrap: 'anywhere' }}>
              {project.keyNames.join(', ') || 'Private key not known'}
            </Text>
          </Group>
        )}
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
      {isRunning ? (
        <Table.Td colSpan={2}>
          <Text size='xs'>
            {isCancelling
              ? 'Cancelling…'
              : pause
                ? `Server is busy, trying again in ${pause} s`
                : progress
                  ? describeProgress(progress)
                  : 'Connecting…'}
          </Text>
          <Progress value={progress?.total ? (100 * progress.done) / progress.total : 0} mt={4} bg='gray.6' />
        </Table.Td>
      ) : (
        <>
          <Table.Td>
            <Text c={isDownloaded ? undefined : 'gray.4'}>
              {isDownloaded ? project.downloadedCount.toLocaleString() : 'Not yet'}
            </Text>
          </Table.Td>
          <Table.Td style={{ whiteSpace: 'nowrap' }}>
            {pullDate ? (
              <>
                <Text>{pullDate.toLocaleDateString(undefined, { dateStyle: 'medium' })}</Text>
                <Text size='xs' c='gray.2'>
                  {pullDate.toLocaleTimeString(undefined, { timeStyle: 'short' })}
                </Text>
              </>
            ) : (
              <Text c='gray.4'>—</Text>
            )}
          </Table.Td>
        </>
      )}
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
            <Tooltip
              label={pullRefusal ?? 'Downloads what is new, then decrypts it'}
              disabled={!pullRefusal && !isDecryption}
            >
              {/* A disabled button does not tell that the mouse is over it */}
              <Box>
                <Button
                  variant='light'
                  size='sm'
                  w={ACTION_WIDTH}
                  leftSection={isDecryption ? <IconLockOpen size={16} /> : <IconDownload size={16} />}
                  disabled={Boolean(pullRefusal)}
                  onClick={actions.onPull}
                >
                  {isDecryption ? 'Decrypt' : 'Download'}
                </Button>
              </Box>
            </Tooltip>
          )}
          {view === 'encrypted' ? (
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
            <Menu position='bottom-end'>
              <Menu.Target>
                <ActionIcon variant='transparent' aria-label={`Other actions on ${project.name}`} disabled={isRunning}>
                  <IconDots size={18} />
                </ActionIcon>
              </Menu.Target>
              <Menu.Dropdown>
                <ActionItem icon={IconCopy} refusal={copyRefusal} onClick={actions.onCopy}>
                  Copy to…
                </ActionItem>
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
