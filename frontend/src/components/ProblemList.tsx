import { Group, List, Stack, Text, Title } from '@mantine/core'
import type { ReactNode } from 'react'
import type { Problem } from '../api'
import { plural } from '../plural'

const MAX_PROBLEMS = 10

interface ProblemListProps {
  title: string
  problems: Problem[]
  /** Shown next to the title. */
  children?: ReactNode
}

/** Sums up what went wrong, if anything. The details of each submission are in the log. */
export function ProblemList({ title, problems, children }: ProblemListProps) {
  const othersCount = problems.length - MAX_PROBLEMS

  if (!problems.length) return null
  return (
    <Stack gap='xs'>
      <Group justify='space-between'>
        <Title order={5}>{title}</Title>
        {children}
      </Group>
      <List>
        {problems.slice(0, MAX_PROBLEMS).map(({ message, submissionsCount }) => (
          <List.Item key={message} style={{ overflowWrap: 'anywhere' }}>
            {submissionsCount > 0 && (
              <>
                <b>{plural(submissionsCount, 'submission')}</b>:{' '}
              </>
            )}
            {message}
          </List.Item>
        ))}
      </List>
      {othersCount > 0 && <Text size='xs'>{plural(othersCount, 'other')} in the log</Text>}
    </Stack>
  )
}
