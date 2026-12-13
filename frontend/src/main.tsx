import '@fontsource/roboto/400.css'
import '@fontsource/roboto/500.css'
import '@fontsource/roboto/700.css'
import '@mantine/core/styles.css'
import '@mantine/notifications/styles.css'
import './theme/focusRing.css'

import { type CSSVariablesResolver, MantineProvider } from '@mantine/core'
import { Notifications } from '@mantine/notifications'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { App } from './App'
import { ErrorBoundary } from './components/ErrorBoundary'
import { cssVariablesResolverKobo, themeKobo } from './theme'

/** The grays of Kobo go from dark to light, so the secondary texts of Mantine would be too pale. */
const cssVariablesResolver: CSSVariablesResolver = (theme) => {
  const { variables, light, dark } = cssVariablesResolverKobo(theme)
  return {
    variables,
    light: {
      ...light,
      '--mantine-color-dimmed': 'var(--mantine-color-gray-2)',
      '--mantine-color-text': 'var(--mantine-color-gray-1)',
    },
    dark,
  }
}

createRoot(document.getElementById('root') as HTMLElement).render(
  <StrictMode>
    <MantineProvider theme={themeKobo} cssVariablesResolver={cssVariablesResolver}>
      <Notifications position='bottom-right' />
      <ErrorBoundary>
        <App />
      </ErrorBoundary>
    </MantineProvider>
  </StrictMode>,
)
