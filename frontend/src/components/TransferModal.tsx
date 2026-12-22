import { Alert, Button, Center, Checkbox, Group, Loader, Modal, Progress, Stack, Text } from '@mantine/core'
import { useDidUpdate } from '@mantine/hooks'
import { type ReactNode, useRef } from 'react'
import type { PushResult } from '../api'
import { describeProgress } from '../progress'
import type { Transfer } from '../useTransfer'
import { LogButton } from './LogButton'
import { PushSummary } from './PushSummary'

interface TransferModalProps {
  title: string
  /** Starts the title of the report. */
  operation: 'Copy' | 'Upload'
  accountName: string
  transfer: Transfer
  /** What has to be chosen before. */
  children: ReactNode
  sendLabel: string
  /** Everything was chosen. */
  canSend: boolean
  onClose: () => void
  onSend: () => void
}

function getResultTitle(operation: string, { isCancelled, isComplete, interruption }: PushResult) {
  if (isCancelled) return `${operation} cancelled`
  if (interruption) return `${operation} stopped before the end`
  return isComplete ? `${operation} complete` : `${operation} complete, with problems`
}

/** Asks what is needed to send submissions, sends them, then shows the report. */
export function TransferModal({
  title,
  operation,
  accountName,
  transfer,
  children,
  sendLabel,
  canSend,
  onClose,
  onSend,
}: TransferModalProps) {
  const { plan, options, progress, pause, isSending, isCancelling, result, error } = transfer

  const footer = useRef<HTMLDivElement>(null)

  // What was just added, e.g. a warning, may be below what a small window shows
  useDidUpdate(() => {
    // Some browsers return a promise, which React would take for a function to call
    footer.current?.scrollIntoView({ block: 'nearest' })
  }, [error, isSending, plan?.losesEncryption, sendLabel])

  if (result) {
    return (
      <Modal opened onClose={onClose} title={getResultTitle(operation, result)} size='lg'>
        <Stack>
          <Alert type={result.isComplete ? 'success' : 'warning'}>
            To <b>{result.targetName}</b>, on the account {accountName}
          </Alert>
          <PushSummary result={result} operation={operation} />
          <Group justify='flex-end'>
            <LogButton path={result.log} />
            <Button onClick={onClose}>Close</Button>
          </Group>
        </Stack>
      </Modal>
    )
  }

  const isBlocked = Boolean(plan?.losesEncryption && !options.canSendDecrypted)

  return (
    <Modal
      opened
      // A transfer goes on without its window, nobody would see its report
      onClose={() => !isSending && onClose()}
      title={title}
      size='lg'
    >
      <Stack>
        {children}
        {transfer.isPreparing && (
          <Center h={80}>
            <Loader />
          </Center>
        )}
        {plan?.losesEncryption && (
          <Alert type='error'>
            <Stack gap='xs'>
              This data is encrypted, but the project that receives it is not. Whoever has access to that project could
              read it.
              <Checkbox
                label='Copy it decrypted anyway'
                checked={Boolean(options.canSendDecrypted)}
                disabled={isSending}
                onChange={(event) => transfer.setOption('canSendDecrypted', event.currentTarget.checked)}
              />
            </Stack>
          </Alert>
        )}
        {error && <Alert type='error'>{error}</Alert>}
        {isSending && (
          <Stack gap={4}>
            <Text size='xs'>
              {isCancelling
                ? progress?.step === 'upload'
                  ? 'Cancelling, once the submissions in progress are uploaded…'
                  : 'Cancelling…'
                : pause > 0
                  ? `Server is busy, trying again in ${pause} s`
                  : progress
                    ? describeProgress(progress)
                    : 'Preparing the project…'}
            </Text>
            <Progress value={progress?.total ? (100 * progress.done) / progress.total : 0} bg='gray.6' />
          </Stack>
        )}
        <Group justify='flex-end' ref={footer}>
          {isSending && (
            <Button variant='light' onClick={transfer.cancel} disabled={isCancelling}>
              Cancel
            </Button>
          )}
          <Button onClick={onSend} loading={isSending} disabled={!canSend || isBlocked || transfer.isPreparing}>
            {sendLabel}
          </Button>
        </Group>
      </Stack>
    </Modal>
  )
}
