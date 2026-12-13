import { notifications } from '@mantine/notifications'

export function notifyError(error: unknown) {
  notifications.show({
    color: 'red',
    title: 'It did not work',
    message: error instanceof Error ? error.message : String(error),
    autoClose: false,
  })
}

export function notifySuccess(title: string, message?: string) {
  notifications.show({ color: 'teal', title, message })
}
