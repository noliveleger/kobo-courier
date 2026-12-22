import { Checkbox } from '@mantine/core'

interface RememberCheckboxProps {
  secret: 'API token' | 'passphrase'
  isSaved: boolean
  onChange: (isSaved: boolean) => void
}

/** Not checked unless the user wants. */
export function RememberCheckbox({ secret, isSaved, onChange }: RememberCheckboxProps) {
  return (
    <Checkbox
      label={`Remember the ${secret} on this computer`}
      description={
        isSaved
          ? 'It is kept in the password manager of the system, and you do not have to type it again'
          : `You have to type it again each time you open KoboCourier. ${
              secret === 'API token'
                ? 'Your account and your data stay on this computer'
                : 'Your key and your data stay on this computer'
            }`
      }
      checked={isSaved}
      onChange={(event) => onChange(event.currentTarget.checked)}
    />
  )
}
