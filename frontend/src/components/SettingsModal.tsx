import { Checkbox, Input, Modal, Slider, Stack } from '@mantine/core'
import { useState } from 'react'
import { type Account, type AppState, api } from '../api'
import { notifyError } from '../notify'

interface SettingsModalProps {
  account: Account
  maxThreads: number
  onChange: (state: AppState) => void
  onClose: () => void
}

/** The settings of the current account, and of its server. */
export function SettingsModal({ account, maxThreads, onChange, onClose }: SettingsModalProps) {
  const host = new URL(account.kpiUrl).host
  const [threads, setThreads] = useState(account.threads)

  return (
    <Modal opened onClose={onClose} title={`Settings of ${account.name}`}>
      <Stack>
        <Input.Wrapper
          labelElement='div'
          label={`Maximum simultaneous HTTP connections: ${threads}`}
          description={`More is faster, as long as the server can take it. All your accounts and transfers on ${host} share them`}
        >
          <Slider
            mt='xs'
            mb='xl'
            mx='xs'
            min={1}
            max={maxThreads}
            marks={[1, maxThreads / 4, maxThreads / 2, (maxThreads * 3) / 4, maxThreads].map((value) => ({
              value,
              label: value,
            }))}
            label={null}
            // Mantine expects light grays first, see `main.tsx`
            styles={{
              root: { '--slider-track-bg': 'var(--mantine-color-gray-6)' },
              mark: { border: 'none' },
              markLabel: { color: 'var(--mantine-color-dimmed)' },
            }}
            thumbLabel='Maximum simultaneous HTTP connections'
            value={threads}
            onChange={setThreads}
            onChangeEnd={(value) => {
              api.setThreads(account.kpiUrl, value).then(onChange, (error) => {
                setThreads(account.threads)
                notifyError(error)
              })
            }}
          />
        </Input.Wrapper>
        <Input.Wrapper
          labelElement='div'
          label='Transcripts, translations and qualitative analysis'
          description='They are always downloaded with the submissions'
        >
          <Checkbox
            mt='xs'
            label='Also upload them to other projects'
            description='It is slower, and the automatic ones become manual. You can still choose each time you upload a project'
            checked={account.sendsSupplements}
            onChange={(event) =>
              api.setSupplements(account.name, event.currentTarget.checked).then(onChange, notifyError)
            }
          />
        </Input.Wrapper>
      </Stack>
    </Modal>
  )
}
