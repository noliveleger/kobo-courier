import { useCallback, useEffect, useRef, useState } from 'react'
import { type Progress, type PushOptions, type PushPlan, type PushResult, api, listen } from './api'

export type Transfer = ReturnType<typeof useTransfer>

/**
 * Prepares then sends submissions.
 *
 * `source` is the uid of a downloaded project or the path of a ZIP file, once it is chosen. Without `targetUid`, a project
 * is sent to a new one. `defaultOptions` are the ones to start with. `canPlan` is false as long as there is nothing to tell.
 */
export function useTransfer(
  source: string | undefined,
  accountName: string,
  targetUid: string | null,
  { canPlan = true, defaultOptions = {} }: { canPlan?: boolean; defaultOptions?: PushOptions } = {},
) {
  const [plan, setPlan] = useState<PushPlan>()
  const [options, setOptions] = useState(defaultOptions)
  const [progress, setProgress] = useState<Progress>()
  const [pause, setPause] = useState(0)
  const [isSending, setIsSending] = useState(false)
  const [isCancelling, setIsCancelling] = useState(false)
  const [result, setResult] = useState<PushResult>()
  const [error, setError] = useState<string>()
  const isCancelRequested = useRef(false)

  useEffect(() => {
    let isObsolete = false
    setPlan(undefined)
    setError(undefined)
    if (source && canPlan) {
      api.preparePush(source, accountName, targetUid).then(
        (newPlan) => !isObsolete && setPlan(newPlan),
        (e) => !isObsolete && setError(e.message),
      )
    }
    return () => {
      isObsolete = true
    }
  }, [source, accountName, targetUid, canPlan])

  useEffect(() => listen('progress', (detail) => detail.uid === source && setProgress(detail)), [source])
  useEffect(() => listen('pause', (detail) => detail.uid === source && setPause(detail.seconds)), [source])

  const loadPlan = useCallback(async () => {
    const newPlan = await api.preparePush(source ?? '', accountName, targetUid)
    setPlan(newPlan)
    return newPlan
  }, [source, accountName, targetUid])

  /** `name` is the one of the new project, if any. `prepare` is done before, and tells whether to go on. */
  async function send(name?: string, prepare?: () => Promise<boolean>) {
    if (!source) return
    isCancelRequested.current = false
    setError(undefined)
    setIsSending(true)
    try {
      if (prepare && (!(await prepare()) || isCancelRequested.current)) return
      setResult(await api.push(source, accountName, targetUid, name || null, options))
    } catch (e) {
      setError((e as Error).message)
    } finally {
      setIsSending(false)
      setIsCancelling(false)
      setProgress(undefined)
      setPause(0)
    }
  }

  async function cancel() {
    if (!source) return
    isCancelRequested.current = true
    setIsCancelling(true)
    try {
      await api.cancel(source, targetUid)
    } catch (e) {
      setIsCancelling(false)
      setError((e as Error).message)
    }
  }

  return {
    plan,
    options,
    setOption: (option: keyof PushOptions, value: boolean) =>
      setOptions((previous) => ({ ...previous, [option]: value })),
    progress,
    /** Seconds left before a busy server is asked again. */
    pause,
    isPreparing: Boolean(source) && canPlan && !plan && !error && !isSending,
    isSending,
    isCancelling,
    result,
    error,
    setError,
    loadPlan,
    send,
    cancel,
  }
}
