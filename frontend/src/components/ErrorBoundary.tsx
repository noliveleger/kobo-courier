import { Alert, Button, Stack, Text } from '@mantine/core'
import { Component, type ReactNode } from 'react'

interface ErrorBoundaryProps {
  children: ReactNode
}

/** React removes everything from the page when a component fails. Show what happened instead. */
export class ErrorBoundary extends Component<ErrorBoundaryProps, { error?: Error }> {
  state: { error?: Error } = {}

  static getDerivedStateFromError(error: Error) {
    return { error }
  }

  render() {
    if (!this.state.error) return this.props.children
    return (
      <Alert type='error' title='This page could not be displayed'>
        <Stack align='flex-start'>
          <Text>
            This is a bug of KoboCourier, nothing is lost. Please report this message: {this.state.error.message}
          </Text>
          <Button variant='light' onClick={() => this.setState({ error: undefined })}>
            Try again
          </Button>
        </Stack>
      </Alert>
    )
  }
}
