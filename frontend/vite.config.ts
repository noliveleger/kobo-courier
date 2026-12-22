import react from '@vitejs/plugin-react'
import { type Plugin, defineConfig } from 'vite'

// The page only shows what Python gives it, so it never has to reach anything.
// pywebview needs `unsafe-eval` to connect it to Python.
const POLICY = [
  "default-src 'none'",
  "script-src 'self' 'unsafe-eval'",
  "style-src 'self' 'unsafe-inline'",
  "img-src 'self' data:",
  "font-src 'self' data:",
].join('; ')

const contentSecurityPolicy: Plugin = {
  name: 'content-security-policy',
  // The development server would not work with it
  apply: 'build',
  transformIndexHtml: () => [
    { tag: 'meta', attrs: { 'http-equiv': 'Content-Security-Policy', content: POLICY }, injectTo: 'head-prepend' },
  ],
}

export default defineConfig({
  base: './',
  plugins: [react(), contentSecurityPolicy],
  build: { outDir: '../src/kobo_courier/ui/dist', emptyOutDir: true },
})
