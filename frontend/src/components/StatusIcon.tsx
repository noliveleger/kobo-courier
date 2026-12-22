import { Tooltip } from '@mantine/core'
import { IconArchive, IconFileCheck, IconPencil } from '@tabler/icons-react'
import type { ProjectStatus } from '../api'

/** Same colors as in KPI. */
const STATUSES = {
  archived: { label: 'Archived', icon: IconArchive, color: 'amber' },
  deployed: { label: 'Deployed', icon: IconFileCheck, color: 'blue' },
  draft: { label: 'Draft', icon: IconPencil, color: 'teal' },
}

export function StatusIcon({ status }: { status: ProjectStatus }) {
  const { label, icon: Icon, color } = STATUSES[status]
  return (
    <Tooltip label={label}>
      <Icon
        size={18}
        role='img'
        aria-label={label}
        color={`var(--mantine-color-${color}-5)`}
        style={{ flexShrink: 0 }}
      />
    </Tooltip>
  )
}
