import { Alert, Button, Center, Checkbox, Group, List, Loader, Modal, Progress, Stack, Text } from '@mantine/core'
import type { ReactNode } from 'react'
import type { PushOptions, PushResult } from '../api'
import { plural } from '../plural'
import type { Transfer } from '../useTransfer'
import { TransferErrors } from './TransferErrors'

interface TransferModalProps {
  title: string
  accountName: string
  transfer: Transfer
  /** What has to be chosen before. */
  children: ReactNode
  onClose: () => void
  onSend: () => void
}

function getResultTitle({ isCancelled, isComplete, isInterrupted }: PushResult) {
  if (isCancelled) return 'Transfer cancelled'
  if (isInterrupted) return 'Transfer stopped before the end'
  return isComplete ? 'Transfer complete' : 'Transfer complete, with problems'
}

/** Tells what is going to be uploaded, uploads it, then shows the report. */
export function TransferModal({ title, accountName, transfer, children, onClose, onSend }: TransferModalProps) {
  const { plan, options, progress, pause, isSending, isCancelling, result, error } = transfer

  if (result) {
    return (
      <Modal opened onClose={onClose} title={getResultTitle(result)} size='lg'>
        <Stack>
          <Alert type={result.isComplete ? 'success' : 'warning'}>
            To <b>{result.targetName}</b>, on the account {accountName}
          </Alert>
          <Text style={{ whiteSpace: 'pre-wrap', overflowWrap: 'anywhere' }}>{result.report}</Text>
          {result.errorLog && <TransferErrors errors={result.errors} errorLog={result.errorLog} />}
          <Group justify='flex-end'>
            <Button onClick={onClose}>Close</Button>
          </Group>
        </Stack>
      </Modal>
    )
  }

  const sentCount = plan ? plan.submissionsCount + (options.canSendDrafts ? plan.draftsCount : 0) : 0
  const hasSupplements = plan && !plan.supplementsRefusal && options.canSendSupplements
  const isBlocked = Boolean(plan?.losesEncryption && !options.canSendDecrypted)

  function getOptionProps(option: keyof PushOptions) {
    return {
      checked: Boolean(options[option]),
      disabled: isSending,
      onChange: (event: { currentTarget: HTMLInputElement }) => transfer.setOption(option, event.currentTarget.checked),
    }
  }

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
        {plan && (
          <>
            {plan.otherFormIds.length > 0 && (
              <Alert type='warning'>
                This file seems to come from another project ({plan.otherFormIds.join(', ')}). The submissions that were
                collected with a version of the form that this project does not have will not be uploaded.
              </Alert>
            )}
            <List>
              <List.Item>{plural(sentCount, 'submission')} to upload</List.Item>
              {plan.versionsCount > 0 && (
                <List.Item>{plural(plan.versionsCount, 'version')} of the form to deploy</List.Item>
              )}
              {plan.statusesCount > 0 && (
                <List.Item>
                  {plural(plan.statusesCount, 'validation status', 'validation statuses')} to upload
                </List.Item>
              )}
              {plan.isEncrypted && <List.Item>Encrypted on this computer before they are uploaded</List.Item>}
            </List>
            {plan.lostCount > 0 && (
              <Alert type='warning'>
                {plural(plan.lostCount, 'submission')} missing from the file, although Enketo lists them. They may still
                be in the browser.
              </Alert>
            )}
            {plan.draftsCount > 0 && (
              <Checkbox
                label={`Also upload ${plural(plan.draftsCount, 'draft')}`}
                description='They may be incomplete, and hold data of hidden questions'
                {...getOptionProps('canSendDrafts')}
              />
            )}
            <Checkbox
              label='Also upload the submissions that do not say their version of the form'
              description='As if they were collected with the current one. They may lose files'
              {...getOptionProps('isVersionOptional')}
            />
            {plan.losesEncryption && (
              <Alert type='error'>
                <Stack gap='xs'>
                  This data is encrypted, but the project that receives it is not. Whoever has access to that project
                  could read it.
                  <Checkbox label='Upload it decrypted anyway' {...getOptionProps('canSendDecrypted')} />
                </Stack>
              </Alert>
            )}
          </>
        )}
        {error && <Alert type='error'>{error}</Alert>}
        {isSending && (
          <Stack gap={4}>
            <Text size='xs'>
              {isCancelling
                ? 'Cancelling, once the submissions in progress are uploaded…'
                : pause > 0
                  ? `Server is busy, trying again in ${pause} s`
                  : progress
                    ? `Uploading: ${progress.done.toLocaleString()} of ${progress.total.toLocaleString()}`
                    : 'Preparing the project…'}
            </Text>
            <Progress value={progress?.total ? (100 * progress.done) / progress.total : 0} bg='gray.6' />
          </Stack>
        )}
        <Group justify='flex-end'>
          {isSending && (
            <Button variant='light' onClick={transfer.cancel} disabled={isCancelling}>
              Cancel
            </Button>
          )}
          <Button
            onClick={onSend}
            loading={isSending}
            disabled={!plan || isBlocked || !(sentCount || plan.versionsCount || plan.statusesCount || hasSupplements)}
          >
            Upload {sentCount > 0 && plural(sentCount, 'submission')}
          </Button>
        </Group>
      </Stack>
    </Modal>
  )
}
