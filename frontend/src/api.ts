/** Calls the methods of `Bridge`, in `src/kobo_courier/ui/bridge.py`. */

export interface Account {
  name: string
  username: string
  kpiUrl: string
  isCurrent: boolean
  /** How many submissions its server transfers at once. */
  threads: number
}

export interface AppState {
  accounts: Account[]
  /** `{name: address of KPI}` */
  servers: Record<string, string>
  maxThreads: number
  storageDir: string
}

export type FileKind = 'export' | 'key' | 'new-key' | 'xlsform'

export interface Key {
  name: string
  fingerprint: string
  projects: string[]
  /** Where the private key was when it was added. */
  path: string
  /** The ones that hold it, none if the private key is not there anymore. */
  files: string[]
}

export interface EncryptionPlan {
  name: string
  hasPublicKey: boolean
  /** The registered key that goes with the public key of the form. */
  keyName: string | null
}

export interface PushOptions {
  canSendDecrypted?: boolean
  canSendDrafts?: boolean
  canSendSupplements?: boolean
}

export interface PushPlan {
  submissionsCount: number
  draftsCount: number
  /** Submissions that Enketo lists, but did not export. */
  lostCount: number
  versionsCount: number
  /** Submissions whose validation status is to send. */
  statusesCount: number
  /** Submissions whose transcripts, translations or analysis are to send. */
  supplementsCount: number
  /** Why there is nothing to send, or why the project cannot receive it, if so. */
  supplementsRefusal: string | null
  /** The forms that a ZIP file is for, when it is not the one of the target. */
  otherFormIds: string[]
  isEncrypted: boolean
  /** The data is encrypted, and would not be anymore. */
  losesEncryption: boolean
  /** The projects of the server that are copies of the one to send. */
  copyUids: string[]
}

/** The same problem of several submissions. */
export interface Problem {
  message: string
  /** 0 if it is about something else, e.g. the files of the form. */
  submissionsCount: number
}

export interface PushResult {
  /** Versions of the form that were deployed. */
  versionsCount: number
  sentCount: number
  /** Submissions that were there already, but edited since. */
  updatedCount: number
  unchangedCount: number
  failedCount: number
  /** Submissions left out, deleted from the server or not finalized in Enketo. */
  deletedCount: number
  draftsCount: number
  statusesCount: number
  transcriptsCount: number
  translationsCount: number
  /** Responses to the analysis questions. */
  responsesCount: number
  /** The error that stopped it before the end, if so. */
  interruption: string | null
  /** What was not sent, or was lost. */
  errors: Problem[]
  /** What else the user has to know. */
  warnings: Problem[]
  /** Path of the file that tells everything that was done. */
  log: string
  /** Path of the CSV file that lists the errors of each submission, if there are any. */
  errorLog: string | null
  /** The user stopped it before the end. */
  isCancelled: boolean
  isComplete: boolean
  targetUid: string
  targetName: string
}

/** What this computer has for a project. */
interface LocalState {
  downloadedCount: number
  /** When a download last went up to the end, in ISO 8601. */
  pullDate: string | null
  stillEncryptedCount: number
  /** The private keys that it uses, unless their files are not there anymore. */
  keyNames: string[]
}

export interface Project extends LocalState {
  uid: string
  name: string
  owner: string
  status: ProjectStatus
  /** `null` when the account is not allowed to see all of them. */
  submissionsCount: number | null
  /** Why the account cannot encrypt it, download its submissions or add some, if so. */
  encryptRefusal: string | null
  pullRefusal: string | null
  pushRefusal: string | null
  isEncrypted: boolean
  /** Why the form is not encrypted with the registered keys anymore, if so. */
  keyAlert: string | null
}

export interface PullResult extends LocalState {
  /** Submissions downloaded for the first time, then the ones that changed. */
  createdCount: number
  updatedCount: number
  decryptedCount: number
  newVersionsCount: number
  /** Submissions whose transcripts, translations or analysis changed. */
  supplementsCount: number
  /** Files that the form uses, which could not be downloaded. */
  missingFormFilesCount: number
  problems: Problem[]
  /** The error that stopped it before the end, if so. */
  interruption: string | null
  /** Path of the file that tells everything that was done, if anything was. */
  log: string | null
  /** The user stopped it before the end. */
  isCancelled: boolean
  isComplete: boolean
  /** Same as in `Project`. */
  keyAlert: string | null
}

export type ProjectStatus = 'archived' | 'deployed' | 'draft'

/** A project that submissions may be sent to. */
export interface Target {
  uid: string
  name: string
  /** Why it cannot receive them, if so. */
  refusal: string | null
}

export interface Progress {
  /** What is processed: the uid of a project, or the path of a file to upload. */
  uid: string
  step: 'download' | 'decrypt' | 'upload'
  done: number
  total: number
}

/** Everybody waits because a server is too busy. */
export interface Pause {
  /** Same as in `Progress`. */
  uid: string
  /** 0 once it is over. */
  seconds: number
}

export interface PassphraseQuestion {
  key: string
  error: string | null
}

export interface TokenQuestion {
  account: string
  username: string
  /** The server of the account. */
  host: string
  error: string | null
}

interface Events {
  passphrase: PassphraseQuestion
  pause: Pause
  progress: Progress
  token: TokenQuestion
  warning: string
}

type Result = { data: unknown } | { error: { code: string; message: string } }

declare global {
  interface Window {
    pywebview?: { api: Record<string, (...args: unknown[]) => Promise<Result>> }
  }
}

/** An error that the user can understand. `code` is the name of the Python class. */
export class CourierError extends Error {
  constructor(
    public code: string,
    message: string,
  ) {
    super(message)
  }
}

/** Python adds `pywebview` once the page is loaded, which may be before or after this. */
const ready = new Promise<void>((resolve) => {
  if (window.pywebview?.api?.get_state) resolve()
  else window.addEventListener('pywebviewready', () => resolve(), { once: true })
})

async function call<T>(method: string, ...args: unknown[]): Promise<T> {
  await ready
  const api = window.pywebview?.api
  if (!api) throw new Error('The application is not connected')
  const result = await api[method](...args)
  if ('error' in result) throw new CourierError(result.error.code, result.error.message)
  return result.data as T
}

export const api = {
  addAccount: (name: string, server: string, openrosaUrl: string, token: string, isTokenSaved: boolean) =>
    call<AppState>('add_account', name, server, openrosaUrl, token, isTokenSaved),
  /** Without `name`, the key is called like its file. `mustBeCurrent` refuses the previous keys of the project. */
  addKey: (uid: string, path: string, name: string, passphrase: string, isSaved: boolean, mustBeCurrent: boolean) =>
    call<string>('add_key', uid, path, name, passphrase, isSaved, mustBeCurrent),
  /** Answer the event `passphrase` or `token`. `null` gives up. */
  answerQuestion: (answer: string | null, isSaved: boolean) => call<null>('answer_question', answer, isSaved),
  /** Stop `pull` or `push`, which returns what was done soon after. */
  cancel: (source: string, targetUid: string | null) => call<null>('cancel', source, targetUid),
  chooseFile: (kind: FileKind, filename?: string) => call<string | null>('choose_file', kind, filename ?? null),
  getNewKeyPath: (name: string) => call<string>('get_new_key_path', name),
  createKey: (path: string, name: string, passphrase: string, isSaved: boolean) =>
    call<string>('create_key', path, name, passphrase, isSaved),
  encrypt: (source: string, name: string, keyName: string | null) =>
    call<{ uid: string; name: string }>('encrypt', source, name, keyName),
  getKeys: () => call<Key[]>('get_keys'),
  getProjects: () => call<Project[]>('get_projects'),
  getState: () => call<AppState>('get_state'),
  /** `uid` is the project that is sent, if it is not a file. */
  getTargets: (accountName: string, uid?: string) => call<Target[]>('get_targets', accountName, uid ?? null),
  /** Quick: it does not read the submissions. */
  hasSupplements: (uid: string) => call<boolean>('has_supplements', uid),
  openFolder: (uid: string) => call<null>('open_folder', uid),
  openLog: (path: string) => call<null>('open_log', path),
  prepareEncryption: (source: string) => call<EncryptionPlan>('prepare_encryption', source),
  preparePush: (source: string, accountName: string, targetUid: string | null) =>
    call<PushPlan>('prepare_push', source, accountName, targetUid),
  pull: (uid: string) => call<PullResult>('pull', uid),
  push: (source: string, accountName: string, targetUid: string | null, name: string | null, options: PushOptions) =>
    call<PushResult>('push', source, accountName, targetUid, name, options),
  /** Without `name`, the key is called like its file. */
  registerKey: (path: string, name: string, passphrase: string, isSaved: boolean) =>
    call<string>('register_key', path, name, passphrase, isSaved),
  removeAccount: (name: string) => call<AppState>('remove_account', name),
  removeKey: (name: string, withFiles: boolean) => call<null>('remove_key', name, withFiles),
  /** Return where the user saved it, if they did. */
  setThreads: (kpiUrl: string, threads: number) => call<AppState>('set_threads', kpiUrl, threads),
  /** Forget that a project uses the registered keys, once its form has another key. */
  unlinkKeys: (uid: string) => call<null>('unlink_keys', uid),
  useAccount: (name: string) => call<AppState>('use_account', name),
}

/** Listen to what Python tells by itself. Return the function that stops it. */
export function listen<Name extends keyof Events>(name: Name, callback: (detail: Events[Name]) => void) {
  const listener = (event: Event) => callback((event as CustomEvent<Events[Name]>).detail)
  window.addEventListener(`courier:${name}`, listener)
  return () => window.removeEventListener(`courier:${name}`, listener)
}
