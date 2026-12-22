import { Input, Modal, Slider } from '@mantine/core'
import { useState } from 'react'
import { type Account, type AppState, api } from '../api'
import { notifyError } from '../notify'

interface SettingsModalProps {
  account: Account
  maxThreads: number
  onChange: (state: AppState) => void
  onClose: () => void
}

/** The settings of the server of the current account. */
export function SettingsModal({ account, maxThreads, onChange, onClose }: SettingsModalProps) {
  const host = new URL(account.kpiUrl).host
  const [threads, setThreads] = useState(account.threads)

  return (
    <Modal opened onClose={onClose} title={`Connection to ${host}`}>
      <Input.Wrapper
        labelElement='div'
        label={`Maximum simultaneous HTTP connections: ${threads}`}
        description={`How many submissions are transferred at once. 4 is a safe choice. More is faster, but a server that gets too many requests slows down, or blocks you for a few minutes. If transfers stop with errors, choose a lower number. All your accounts on ${host} share this setting`}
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
    </Modal>
  )
}
