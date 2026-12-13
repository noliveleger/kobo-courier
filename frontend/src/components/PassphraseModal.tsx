import { Button, Checkbox, Group, Modal, PasswordInput, Stack, Text } from '@mantine/core'
import { type FormEvent, useEffect, useState } from 'react'
import { type PassphraseQuestion, api, listen } from '../api'

/** Asks for the passphrase of a key whenever Python needs it. */
export function PassphraseModal() {
  const [question, setQuestion] = useState<PassphraseQuestion>()
  const [passphrase, setPassphrase] = useState('')
  const [isSaved, setIsSaved] = useState(true)

  useEffect(
    () =>
      listen('passphrase', (detail) => {
        setPassphrase('')
        setQuestion(detail)
      }),
    [],
  )

  function answer(value: string | null) {
    setQuestion(undefined)
    api.answerPassphrase(value, isSaved)
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    answer(passphrase)
  }

  return (
    <Modal opened={Boolean(question)} onClose={() => answer(null)} title='Passphrase'>
      <form onSubmit={submit}>
        <Stack gap='md'>
          <Text>
            The private key <b>{question?.key}</b> is protected.
          </Text>
          <PasswordInput
            label='Passphrase'
            value={passphrase}
            error={question?.error}
            onChange={(event) => setPassphrase(event.currentTarget.value)}
            data-autofocus
            required
          />
          <Checkbox
            label='Let the system remember it'
            checked={isSaved}
            onChange={(event) => setIsSaved(event.currentTarget.checked)}
          />
          <Group justify='flex-end'>
            <Button type='submit'>Decrypt</Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  )
}
