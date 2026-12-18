import type { Project } from './api'

/** Why the data of a project cannot be encrypted, if so. */
export function getEncryptRefusal(project: Project) {
  if (project.isEncrypted) return 'it is already encrypted'
  if (project.encryptRefusal) return project.encryptRefusal
  if (project.submissionsCount === null) return 'your account cannot see all its submissions, it may not be empty'
  if (project.submissionsCount > 0) return 'it already has submissions'
  return null
}

/** Why there is no private key to locate, if so. */
export function getKeyRefusal(project: Project) {
  if (!project.isEncrypted) return 'it is not encrypted'
  // A form may have had several keys, so the missing one may not be the one that is known
  if (project.keyAlert || project.stillEncryptedCount > 0 || !project.keyNames.length) return null
  return `its key is already known (${project.keyNames.join(', ')})`
}
