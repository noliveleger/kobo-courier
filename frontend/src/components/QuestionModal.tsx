import { Button, Group, Modal, PasswordInput, Stack, Text } from '@mantine/core'
import { type FormEvent, type ReactNode, useCallback, useEffect, useState } from 'react'
import { api, listen } from '../api'
import { RememberCheckbox } from './RememberCheckbox'

interface Question {
  label: string
  secret: 'API token' | 'passphrase'
  text: ReactNode
  buttonLabel: string
  /** Why the previous answer was refused, if so. */
  error: string | null
}

/** Asks for the passphrase of a key or the API token of an account, whenever Python needs it. */
export function QuestionModal() {
  const [question, setQuestion] = useState<Question>()
  const [isOpen, setIsOpen] = useState(false)
  const [answer, setAnswer] = useState('')
  const [isSaved, setIsSaved] = useState(false)

  const ask = useCallback((newQuestion: Question) => {
    setQuestion(newQuestion)
    setAnswer('')
    // It is the same question again otherwise
    if (!newQuestion.error) setIsSaved(false)
    setIsOpen(true)
  }, [])

  useEffect(
    () =>
      listen('passphrase', ({ key, error }) =>
        ask({
          label: 'Passphrase',
          secret: 'passphrase',
          text: (
            <>
              The private key <b>{key}</b> is protected.
            </>
          ),
          buttonLabel: 'Decrypt',
          error,
        }),
      ),
    [ask],
  )
  useEffect(
    () =>
      listen('token', ({ account, username, host, error }) =>
        ask({
          label: 'API token',
          secret: 'API token',
          text: (
            <>
              The API token of <b>{account}</b> is not saved. Sign in to {host} as {username} to find it, under Account
              settings &gt; Security.
            </>
          ),
          buttonLabel: 'Connect',
          error,
        }),
      ),
    [ask],
  )

  function close(value: string | null) {
    setIsOpen(false)
    api.answerQuestion(value, isSaved)
  }

  function submit(event: FormEvent) {
    event.preventDefault()
    close(answer)
  }

  return (
    <Modal opened={isOpen} onClose={() => close(null)} title={question?.label}>
      <form onSubmit={submit}>
        <Stack gap='md'>
          <Text>{question?.text}</Text>
          <PasswordInput
            label={question?.label}
            value={answer}
            error={question?.error}
            onChange={(event) => setAnswer(event.currentTarget.value)}
            data-autofocus
            required
          />
          <RememberCheckbox secret={question?.secret ?? 'passphrase'} isSaved={isSaved} onChange={setIsSaved} />
          <Group justify='flex-end'>
            <Button type='submit'>{question?.buttonLabel}</Button>
          </Group>
        </Stack>
      </form>
    </Modal>
  )
}
