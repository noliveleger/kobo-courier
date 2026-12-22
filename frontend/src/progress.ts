import type { Progress } from './api'

const STEPS = { download: 'Downloading', decrypt: 'Decrypting', upload: 'Uploading' }

export const describeProgress = ({ step, done, total }: Progress) =>
  `${STEPS[step]}: ${done.toLocaleString()} of ${total.toLocaleString()}`
