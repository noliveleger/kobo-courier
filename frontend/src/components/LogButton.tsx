import { Button } from '@mantine/core'
import { IconExternalLink } from '@tabler/icons-react'
import { api } from '../api'
import { notifyError } from '../notify'

interface LogButtonProps {
  label?: string
  path: string
}

/** Opens a file of the `reports` folder of a project. */
export function LogButton({ label = 'Open the log', path }: LogButtonProps) {
  return (
    <Button
      variant='light'
      size='sm'
      leftSection={<IconExternalLink size={16} />}
      onClick={() => api.openLog(path).catch(notifyError)}
    >
      {label}
    </Button>
  )
}
