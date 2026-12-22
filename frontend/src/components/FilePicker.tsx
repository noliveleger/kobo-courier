import { Button, Group, TextInput } from '@mantine/core'
import { type FileKind, api } from '../api'
import { notifyError } from '../notify'

interface FilePickerProps {
  kind: FileKind
  label: string
  /** Shown under the label. */
  description?: string
  path: string
  /** Name to suggest for a new file. */
  filename?: string
  onChange: (path: string) => void
}

/** Only the system knows the path of a file, so it is the one that asks for it. */
export function FilePicker({ kind, label, description, path, filename, onChange }: FilePickerProps) {
  async function choose() {
    try {
      const chosenPath = await api.chooseFile(kind, filename)
      if (chosenPath) onChange(chosenPath)
    } catch (e) {
      notifyError(e)
    }
  }

  return (
    <Group align='flex-end' gap='xs' wrap='nowrap'>
      <TextInput
        label={label}
        description={description}
        value={path}
        title={path}
        placeholder='No file chosen'
        readOnly
        flex={1}
      />
      <Button variant='light' onClick={choose}>
        Choose…
      </Button>
    </Group>
  )
}
