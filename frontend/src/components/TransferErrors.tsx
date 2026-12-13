import { Button, Group, List, Stack, Text, Title } from '@mantine/core'
import { IconDownload } from '@tabler/icons-react'
import { type PushError, api } from '../api'
import { notifyError, notifySuccess } from '../notify'
import { plural } from '../plural'

const MAX_ERRORS = 10

/** Sums up what went wrong in a transfer. The details of each submission are in `errorLog`. */
export function TransferErrors({ errors, errorLog }: { errors: PushError[]; errorLog: string }) {
  const othersCount = errors.length - MAX_ERRORS

  async function save() {
    try {
      const path = await api.saveErrorLog(errorLog)
      if (path) notifySuccess('Error log saved', path)
    } catch (e) {
      notifyError(e)
    }
  }

  return (
    <Stack gap='xs'>
      <Group justify='space-between'>
        <Title order={5}>Errors</Title>
        <Button variant='light' size='sm' leftSection={<IconDownload size={16} />} onClick={save}>
          Download the error log (CSV)
        </Button>
      </Group>
      <List>
        {errors.slice(0, MAX_ERRORS).map(({ message, submissionsCount }) => (
          <List.Item key={message} style={{ overflowWrap: 'anywhere' }}>
            <b>{plural(submissionsCount, 'submission')}</b>: {message}
          </List.Item>
        ))}
      </List>
      {othersCount > 0 && <Text size='xs'>{plural(othersCount, 'other error')} in the log</Text>}
    </Stack>
  )
}
