import { Pill } from '@mantine/core'
import type { ProjectStatus } from '../api'

/** Same colors as in KPI. */
export function StatusBadge({ status }: { status: ProjectStatus }) {
  if (status === 'archived') return <Pill variant='amber-light'>Archived</Pill>
  if (status === 'deployed') return <Pill variant='blue-light'>Deployed</Pill>
  return <Pill variant='teal-light'>Draft</Pill>
}
