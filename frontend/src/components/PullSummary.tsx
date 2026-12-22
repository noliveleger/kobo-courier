import { Group, List, Stack, Text } from '@mantine/core'
import type { PullResult } from '../api'
import { plural } from '../plural'
import { LogButton } from './LogButton'
import { ProblemList } from './ProblemList'

/** Sums up a download that did not go well. The details of each submission are in its log. */
export function PullSummary({ result }: { result: PullResult }) {
  const { interruption, problems, log } = result

  return (
    <Stack>
      {interruption && (
        <Text style={{ overflowWrap: 'anywhere' }}>
          Stopped before the end. {interruption}. The next time, it carries on from there.
        </Text>
      )}
      <List>
        {describeWork(result).map((line) => (
          <List.Item key={line}>{line}</List.Item>
        ))}
      </List>
      <ProblemList title='Problems' problems={problems} />
      {log && (
        <Group justify='flex-end'>
          <LogButton path={log} />
        </Group>
      )}
    </Stack>
  )
}

function describeWork({
  createdCount,
  updatedCount,
  decryptedCount,
  downloadedCount,
  stillEncryptedCount,
  missingFormFilesCount,
}: PullResult) {
  const encrypted = stillEncryptedCount ? `, ${stillEncryptedCount.toLocaleString()} still encrypted` : ''
  return [
    createdCount && `${plural(createdCount, 'new submission')} downloaded`,
    updatedCount && `${plural(updatedCount, 'submission')} downloaded again`,
    decryptedCount && `${plural(decryptedCount, 'submission')} decrypted`,
    missingFormFilesCount && `${plural(missingFormFilesCount, 'file')} of the form could not be downloaded`,
    `${plural(downloadedCount, 'submission')} on this computer${encrypted}`,
  ].filter((line) => typeof line === 'string')
}
