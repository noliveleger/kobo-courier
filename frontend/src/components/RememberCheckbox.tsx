import { Checkbox } from '@mantine/core'

interface RememberCheckboxProps {
  isSaved: boolean
  onChange: (isSaved: boolean) => void
}

/** Goes with a passphrase or an API token. Not checked unless the user wants. */
export function RememberCheckbox({ isSaved, onChange }: RememberCheckboxProps) {
  return (
    <Checkbox
      label='Save it in the keyring of the system'
      description='Otherwise, it is forgotten once the application is closed'
      checked={isSaved}
      onChange={(event) => onChange(event.currentTarget.checked)}
    />
  )
}
