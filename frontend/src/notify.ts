import { notifications } from '@mantine/notifications'

export function notifyError(error: unknown) {
  notifications.show({
    color: 'red',
    title: 'It did not work',
    message: error instanceof Error ? error.message : String(error),
    autoClose: false,
  })
}

/** The form of a project is not encrypted with the registered keys anymore. */
export function notifyKeyAlert(projectName: string, message: string) {
  notifications.show({ color: 'red', title: `${projectName}: its key changed`, message, autoClose: false })
}

export function notifySuccess(title: string, message?: string) {
  notifications.show({ color: 'teal', title, message })
}
