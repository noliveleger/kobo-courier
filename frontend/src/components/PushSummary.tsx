import { List, Stack, Text } from '@mantine/core'
import type { PushResult } from '../api'
import { plural } from '../plural'
import { LogButton } from './LogButton'
import { ProblemList } from './ProblemList'

interface PushSummaryProps {
  result: PushResult
  operation: 'Copy' | 'Upload'
}

/** Sums up what was sent to a project. The details of each submission are in its log. */
export function PushSummary({ result, operation }: PushSummaryProps) {
  const { interruption, isCancelled, errors, warnings, errorLog } = result
  const work = describeWork(result)

  return (
    <Stack>
      {(interruption || isCancelled) && (
        <Text style={{ overflowWrap: 'anywhere' }}>
          {interruption && `${interruption}. `}
          To carry on, {operation.toLowerCase()} it again to the same project: what is already there is left out.
        </Text>
      )}
      <List>
        {(work.length ? work : ['Nothing was uploaded']).map((line) => (
          <List.Item key={line}>{line}</List.Item>
        ))}
      </List>
      <ProblemList title='Errors' problems={errors}>
        {errorLog && <LogButton label='Open the errors (CSV)' path={errorLog} />}
      </ProblemList>
      <ProblemList title='Warnings' problems={warnings} />
    </Stack>
  )
}

function describeWork({
  versionsCount,
  sentCount,
  updatedCount,
  unchangedCount,
  failedCount,
  deletedCount,
  draftsCount,
  statusesCount,
  transcriptsCount,
  translationsCount,
  responsesCount,
}: PushResult) {
  const supplements = [
    transcriptsCount && plural(transcriptsCount, 'transcript'),
    translationsCount && plural(translationsCount, 'translation'),
    responsesCount && `${plural(responsesCount, 'response')} to the analysis questions`,
  ].filter((text) => typeof text === 'string')
  return [
    versionsCount && `${plural(versionsCount, 'version')} of the form deployed`,
    sentCount && `${plural(sentCount, 'submission')} uploaded`,
    updatedCount && `${plural(updatedCount, 'edited submission')} updated`,
    unchangedCount && `${plural(unchangedCount, 'submission')} already there`,
    failedCount && `${plural(failedCount, 'submission')} could not be uploaded`,
    deletedCount && `${plural(deletedCount, 'submission')} left out, deleted from the original project`,
    draftsCount && `${plural(draftsCount, 'draft')} left out, not finalized in Enketo`,
    statusesCount && `${plural(statusesCount, 'validation status', 'validation statuses')} uploaded`,
    supplements.length && `${supplements.join(', ')} uploaded`,
  ].filter((line) => typeof line === 'string')
}
