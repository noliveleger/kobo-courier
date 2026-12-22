import type { Project } from './api'

/** The ones that are not encrypted anymore must not go unnoticed, nor what is left to decrypt. */
export const concernsEncryption = ({ isEncrypted, keyAlert, stillEncryptedCount }: Project) =>
  isEncrypted || Boolean(keyAlert) || stillEncryptedCount > 0
