import { useMemo, useState } from 'react'
import { commitDraft, processMessages } from './lib/api'
import type { Decision, Draft, PipelineRun, RowState } from './types'

function getErrorMessage(error: unknown): string {
  if (error instanceof Error) return error.message
  return 'Unexpected error'
}

const DEFAULT_TOP = 15
const IDLE: RowState = { status: 'idle', result: null, error: null }

type DraftEdits = Partial<
  Pick<Draft, 'ticket_summary' | 'ticket_description' | 'comment_body'>
>

export default function App() {
  const [top, setTop] = useState(DEFAULT_TOP)
  const [drafts, setDrafts] = useState<Draft[]>([])
  const [metrics, setMetrics] = useState<PipelineRun | null>(null)
  const [loading, setLoading] = useState(false)
  const [loadError, setLoadError] = useState<string | null>(null)
  const [rows, setRows] = useState<Record<string, RowState>>({})
  const [edits, setEdits] = useState<Record<string, DraftEdits>>({})
  const [batchProgress, setBatchProgress] = useState<
    { current: number; total: number } | null
  >(null)

  const counts = useMemo(() => {
    const actionable = drafts.filter((d) => d.decision !== 'skip')
    const done = actionable.filter((d) => rows[d.message_id]?.status === 'done').length
    const failed = actionable.filter((d) => rows[d.message_id]?.status === 'failed').length
    const pending = actionable.filter((d) => {
      const s = rows[d.message_id]?.status
      return s === undefined || s === 'idle' || s === 'failed'
    })
    return {
      total: drafts.length,
      actionable: actionable.length,
      done,
      failed,
      pending: pending.length,
      pendingList: pending,
    }
  }, [drafts, rows])

  function mergedDraft(draft: Draft): Draft {
    const e = edits[draft.message_id]
    if (!e) return draft
    return { ...draft, ...e }
  }

  function setEdit<K extends keyof DraftEdits>(id: string, key: K, value: DraftEdits[K]): void {
    setEdits((prev) => ({ ...prev, [id]: { ...(prev[id] ?? {}), [key]: value } }))
  }

  async function handleProcess(): Promise<void> {
    setLoading(true)
    setLoadError(null)
    setDrafts([])
    setMetrics(null)
    setRows({})
    setEdits({})
    setBatchProgress(null)
    try {
      const resp = await processMessages(top)
      setDrafts(resp.drafts)
      setMetrics(resp)
    } catch (err: unknown) {
      setLoadError(getErrorMessage(err))
    } finally {
      setLoading(false)
    }
  }

  async function commitOne(draft: Draft): Promise<void> {
    const payload = mergedDraft(draft)
    setRows((prev) => ({
      ...prev,
      [draft.message_id]: { status: 'committing', result: null, error: null },
    }))
    try {
      const result = await commitDraft(payload)
      setRows((prev) => ({
        ...prev,
        [draft.message_id]: { status: 'done', result, error: null },
      }))
    } catch (err: unknown) {
      setRows((prev) => ({
        ...prev,
        [draft.message_id]: {
          status: 'failed',
          result: null,
          error: getErrorMessage(err),
        },
      }))
    }
  }

  async function handleApproveAll(): Promise<void> {
    const pending = counts.pendingList
    if (pending.length === 0) return
    for (let i = 0; i < pending.length; i++) {
      setBatchProgress({ current: i + 1, total: pending.length })
      await commitOne(pending[i])
    }
    setBatchProgress(null)
  }

  return (
    <div className="flex h-full flex-col">
      <Header
        counts={counts}
        onApproveAll={handleApproveAll}
        disabledApproveAll={loading || counts.pending === 0}
        batchProgress={batchProgress}
      />

      <main className="scrollable flex-1 overflow-y-auto">
        <div className="mx-auto max-w-4xl space-y-6 px-6 py-10">
          <ProcessBar
            top={top}
            onTopChange={setTop}
            onProcess={handleProcess}
            loading={loading}
            hasResults={drafts.length > 0}
          />

          {metrics && <MetricsBar metrics={metrics} />}

          {loading && <LoadingState top={top} />}
          {loadError && <ErrorBanner message={loadError} />}

          {drafts.length > 0 && (
            <div className="space-y-4">
              {drafts.map((draft) => {
                const e = edits[draft.message_id] ?? {}
                const dirty =
                  (e.ticket_summary !== undefined && e.ticket_summary !== draft.ticket_summary) ||
                  (e.ticket_description !== undefined &&
                    e.ticket_description !== draft.ticket_description) ||
                  (e.comment_body !== undefined && e.comment_body !== draft.comment_body)
                return (
                  <DraftCard
                    key={draft.message_id}
                    draft={draft}
                    edits={e}
                    dirty={dirty}
                    row={rows[draft.message_id] ?? IDLE}
                    onEdit={setEdit}
                    onCommit={() => commitOne(draft)}
                  />
                )
              })}
            </div>
          )}
        </div>
      </main>
    </div>
  )
}

// --- Header ---------------------------------------------------------------

interface HeaderCounts {
  total: number
  actionable: number
  done: number
  failed: number
  pending: number
}

interface HeaderProps {
  counts: HeaderCounts
  onApproveAll: () => void | Promise<void>
  disabledApproveAll: boolean
  batchProgress: { current: number; total: number } | null
}

function Header({
  counts,
  onApproveAll,
  disabledApproveAll,
  batchProgress,
}: HeaderProps) {
  return (
    <header className="sticky top-0 z-10 border-b border-stone-800/80 bg-stone-950/80 backdrop-blur">
      <div className="mx-auto flex h-16 max-w-4xl items-center justify-between px-6">
        <div className="flex items-baseline gap-3">
          <h1 className="font-display text-[28px] leading-none tracking-tight text-stone-50">
            <span className="italic text-brand">Signal</span>Desk
          </h1>
          <span className="hidden text-[10px] uppercase tracking-[0.22em] text-stone-500 sm:inline">
            Teams → Jira review
          </span>
        </div>
        <div className="flex items-center gap-2">
          {counts.total > 0 && (
            <div className="hidden items-center gap-1.5 font-mono text-[11px] text-stone-400 md:flex">
              <CountBadge label="drafts" value={counts.total} tone="neutral" />
              <CountBadge label="actionable" value={counts.actionable} tone="brand" />
              {counts.done > 0 && <CountBadge label="done" value={counts.done} tone="ok" />}
              {counts.failed > 0 && <CountBadge label="failed" value={counts.failed} tone="error" />}
            </div>
          )}
          {counts.actionable > 0 && (
            <button
              type="button"
              onClick={() => void onApproveAll()}
              disabled={disabledApproveAll}
              className="rounded-lg bg-brand px-3 py-1.5 text-xs font-semibold text-stone-950 transition hover:bg-brand-light disabled:cursor-not-allowed disabled:opacity-40"
            >
              {batchProgress
                ? `Approving ${batchProgress.current}/${batchProgress.total}…`
                : `Approve all (${counts.pending})`}
            </button>
          )}
        </div>
      </div>
    </header>
  )
}

interface CountBadgeProps {
  label: string
  value: number
  tone: 'neutral' | 'brand' | 'ok' | 'error'
}

function CountBadge({ label, value, tone }: CountBadgeProps) {
  const cls = {
    neutral: 'border-stone-700 bg-stone-900 text-stone-300',
    brand: 'border-brand/40 bg-brand/10 text-brand-light',
    ok: 'border-emerald-900 bg-emerald-950/60 text-emerald-300',
    error: 'border-red-900 bg-red-950/60 text-red-300',
  }[tone]
  return (
    <span
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 ${cls}`}
    >
      <span className="font-semibold">{value}</span>
      <span className="text-[10px] uppercase tracking-[0.18em]">{label}</span>
    </span>
  )
}

// --- Process bar ----------------------------------------------------------

interface ProcessBarProps {
  top: number
  onTopChange: (n: number) => void
  onProcess: () => void
  loading: boolean
  hasResults: boolean
}

function ProcessBar({ top, onTopChange, onProcess, loading, hasResults }: ProcessBarProps) {
  return (
    <div className="rounded-xl border border-stone-800 bg-stone-900/60 p-5 shadow-glow">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between">
        <div>
          <h2 className="font-display text-[22px] leading-none text-stone-100">Review queue</h2>
          <p className="mt-2 text-sm text-stone-400">
            Pull recent messages from{' '}
            <span className="rounded bg-stone-800/80 px-1.5 py-0.5 font-mono text-[12px] text-stone-200">
              #feature-requests
            </span>
            , draft Jira actions, review and approve per row.
          </p>
        </div>
        <div className="flex items-center gap-3">
          <label className="flex items-center gap-2 text-[11px] uppercase tracking-[0.18em] text-stone-500">
            <span>Top</span>
            <input
              type="number"
              min={1}
              max={50}
              value={top}
              disabled={loading}
              onChange={(e) =>
                onTopChange(Math.max(1, Math.min(50, Number(e.target.value) || 1)))
              }
              className="w-16 rounded-md border border-stone-700 bg-stone-950 px-2 py-1.5 text-center font-mono text-sm text-stone-100 focus:border-brand focus:outline-none focus:ring-1 focus:ring-brand/50 disabled:opacity-50"
            />
          </label>
          <button
            type="button"
            onClick={onProcess}
            disabled={loading}
            className="whitespace-nowrap rounded-lg bg-stone-100 px-4 py-2 text-sm font-medium text-stone-950 transition hover:bg-white disabled:cursor-not-allowed disabled:opacity-40"
          >
            {loading ? 'Processing…' : hasResults ? 'Re-process' : 'Process Messages'}
          </button>
        </div>
      </div>
    </div>
  )
}

// --- Metrics bar (ROI signal) ---------------------------------------------

function MetricsBar({ metrics }: { metrics: PipelineRun }) {
  // Show cost with enough precision to avoid "$0.0000" when it's actually
  // 9e-4. Nano batches cost fractions of a cent; be honest about it.
  const cents = metrics.estimated_cost_usd * 100
  const costStr =
    metrics.estimated_cost_usd >= 0.01
      ? `$${metrics.estimated_cost_usd.toFixed(3)}`
      : `${cents.toFixed(3)}¢`
  return (
    <div className="grid grid-cols-2 gap-px overflow-hidden rounded-xl border border-stone-800 bg-stone-800 sm:grid-cols-5">
      <Metric label="processed" value={`${metrics.total} msg`} />
      <Metric label="elapsed" value={`${metrics.elapsed_seconds.toFixed(1)}s`} />
      <Metric label="llm calls" value={String(metrics.llm_calls)} />
      <Metric label="tokens" value={metrics.total_tokens.toLocaleString()} />
      <Metric label={`cost (${metrics.model})`} value={costStr} />
    </div>
  )
}

function Metric({ label, value }: { label: string; value: string }) {
  return (
    <div className="bg-stone-900/80 px-4 py-3">
      <div className="text-[10px] uppercase tracking-[0.22em] text-stone-500">{label}</div>
      <div className="mt-1 font-mono text-sm text-stone-100">{value}</div>
    </div>
  )
}

function LoadingState({ top }: { top: number }) {
  return (
    <div className="flex items-center gap-3 rounded-xl border border-stone-800 bg-stone-900/40 px-5 py-4 text-sm text-stone-400">
      <span className="relative flex h-2 w-2">
        <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-brand opacity-75" />
        <span className="relative inline-flex h-2 w-2 rounded-full bg-brand" />
      </span>
      <span>
        Processing {top} messages — extract · lookup ARR · dedup · draft…
      </span>
    </div>
  )
}

function ErrorBanner({ message }: { message: string }) {
  return (
    <div className="rounded-xl border border-red-900 bg-red-950/60 px-5 py-4 text-sm text-red-200">
      <div className="font-medium">Processing failed</div>
      <div className="mt-1 font-mono text-xs text-red-300">{message}</div>
    </div>
  )
}

// --- DraftCard ------------------------------------------------------------

interface DraftCardProps {
  draft: Draft
  edits: DraftEdits
  dirty: boolean
  row: RowState
  onEdit: <K extends keyof DraftEdits>(id: string, key: K, value: DraftEdits[K]) => void
  onCommit: () => void | Promise<void>
}

function DraftCard({ draft, edits, dirty, row, onEdit, onCommit }: DraftCardProps) {
  const [expanded, setExpanded] = useState(false)
  const arrLabel = draft.arr
    ? `$${Number(draft.arr).toLocaleString()}`
    : 'ARR unknown'
  const client = draft.client_name ?? (draft.is_feature_request ? 'unknown' : null)
  const isSkip = draft.decision === 'skip'

  return (
    <article
      className={`overflow-hidden rounded-xl border bg-stone-900/50 transition ${
        row.status === 'done'
          ? 'border-emerald-900'
          : row.status === 'failed'
          ? 'border-red-900'
          : isSkip
          ? 'border-stone-800'
          : draft.decision === 'create'
          ? 'border-stone-700 hover:border-brand/50'
          : 'border-stone-700 hover:border-cool/50'
      }`}
    >
      <div className="flex flex-wrap items-start justify-between gap-3 px-5 pt-5">
        <div className="flex flex-wrap items-center gap-2.5">
          <DecisionBadge decision={draft.decision} />
          <span className="font-medium text-stone-100">{draft.sender}</span>
          {client && (
            <span className="text-sm text-stone-500">
              · <span className="font-medium text-stone-300">{client}</span>
              <span className="ml-1.5 rounded-md border border-stone-800 bg-stone-900 px-1.5 py-0.5 font-mono text-[11px] text-stone-400">
                {arrLabel}
              </span>
            </span>
          )}
          {dirty && (
            <span className="rounded-md border border-brand/40 bg-brand/10 px-1.5 py-0.5 font-mono text-[10px] uppercase tracking-[0.15em] text-brand-light">
              edited
            </span>
          )}
        </div>
        <ActionArea draft={draft} row={row} onCommit={onCommit} />
      </div>

      <div className="px-5 pt-3 pb-4">
        <div className="text-[10px] uppercase tracking-[0.22em] text-stone-500">
          Message
        </div>
        <p className="mt-1 whitespace-pre-wrap text-sm leading-relaxed text-stone-300">
          {draft.raw_message}
        </p>
      </div>

      <DraftBody draft={draft} edits={edits} onEdit={onEdit} />
      <Reasoning draft={draft} expanded={expanded} onToggle={() => setExpanded((v) => !v)} />

      {row.status === 'done' && row.result && (
        <div className="border-t border-emerald-900/60 bg-emerald-950/40 px-5 py-3 text-sm text-emerald-200">
          <span className="font-medium">Committed.</span>{' '}
          <span className="font-mono text-xs">
            {row.result.decision === 'create' ? 'Created' : 'Commented on'}{' '}
            <strong className="text-emerald-100">{row.result.jira_key}</strong>
          </span>
          <div className="mt-1 text-xs text-emerald-300/80">
            Teams reply: “{row.result.confirmation_sent}”
          </div>
        </div>
      )}

      {row.status === 'failed' && (
        <div className="border-t border-red-900/60 bg-red-950/40 px-5 py-3 text-sm text-red-200">
          <span className="font-medium">Commit failed.</span>{' '}
          <span className="font-mono text-xs text-red-300">{row.error}</span>
        </div>
      )}
    </article>
  )
}

// --- Decision badge -------------------------------------------------------

function DecisionBadge({ decision }: { decision: Decision }) {
  const cfg = {
    create: {
      text: 'CREATE',
      cls: 'bg-brand/15 text-brand-light border-brand/40',
    },
    update: {
      text: 'UPDATE',
      cls: 'bg-cool/10 text-cool border-cool/40',
    },
    skip: {
      text: 'SKIP',
      cls: 'bg-stone-800/60 text-stone-500 border-stone-700',
    },
  }[decision]
  return (
    <span
      className={`inline-flex items-center rounded-md border px-2 py-0.5 font-mono text-[10px] font-semibold tracking-[0.14em] ${cfg.cls}`}
    >
      {cfg.text}
    </span>
  )
}

// --- Action area ----------------------------------------------------------

interface ActionAreaProps {
  draft: Draft
  row: RowState
  onCommit: () => void | Promise<void>
}

function ActionArea({ draft, row, onCommit }: ActionAreaProps) {
  if (draft.decision === 'skip') {
    return <span className="font-mono text-[11px] text-stone-600">no action</span>
  }
  if (row.status === 'done') {
    return (
      <span className="inline-flex items-center gap-1.5 font-mono text-xs text-emerald-300">
        ✓ {row.result?.jira_key}
      </span>
    )
  }
  if (row.status === 'committing') {
    return (
      <span className="inline-flex items-center gap-2 font-mono text-xs text-stone-400">
        <span className="relative flex h-1.5 w-1.5">
          <span className="absolute inline-flex h-full w-full animate-ping rounded-full bg-stone-400 opacity-75" />
          <span className="relative inline-flex h-1.5 w-1.5 rounded-full bg-stone-200" />
        </span>
        committing…
      </span>
    )
  }
  const label = draft.decision === 'create' ? 'Approve & Create' : 'Approve & Comment'
  return (
    <button
      type="button"
      onClick={() => void onCommit()}
      className="rounded-lg border border-stone-700 bg-stone-900 px-3 py-1.5 text-xs font-medium text-stone-100 transition hover:border-brand/60 hover:bg-stone-800 hover:text-white"
    >
      {label}
    </button>
  )
}

// --- Draft body (with inline editing) -------------------------------------

interface DraftBodyProps {
  draft: Draft
  edits: DraftEdits
  onEdit: <K extends keyof DraftEdits>(id: string, key: K, value: DraftEdits[K]) => void
}

function DraftBody({ draft, edits, onEdit }: DraftBodyProps) {
  if (draft.decision === 'skip') {
    return (
      <div className="border-t border-stone-800/80 bg-stone-900/30 px-5 py-3 text-sm text-stone-500">
        <span className="text-[10px] uppercase tracking-[0.22em] text-stone-600">
          Skipped
        </span>
        <div className="mt-0.5 italic">{draft.skip_reason ?? 'Not a feature request.'}</div>
      </div>
    )
  }

  if (draft.decision === 'update') {
    return (
      <div className="border-t border-cool/20 bg-cool/[0.04]">
        <div className="px-5 pt-3 text-sm text-stone-400">
          <span className="text-[10px] uppercase tracking-[0.22em] text-stone-600">
            Comment on
          </span>{' '}
          <span className="font-mono text-xs text-cool">{draft.matching_jira_key}</span>
          {draft.matching_jira_summary && (
            <span className="text-stone-500"> — {draft.matching_jira_summary}</span>
          )}
        </div>
        <EditableBlock
          label="Comment body (editable)"
          value={edits.comment_body ?? draft.comment_body ?? ''}
          rows={5}
          onChange={(v) => onEdit(draft.message_id, 'comment_body', v)}
        />
      </div>
    )
  }

  // create
  return (
    <div className="border-t border-brand/15 bg-brand/[0.03]">
      <div className="px-5 pt-3">
        <span className="text-[10px] uppercase tracking-[0.22em] text-stone-600">
          Ticket draft (editable)
        </span>
      </div>
      <EditableBlock
        label="Summary"
        value={edits.ticket_summary ?? draft.ticket_summary ?? ''}
        rows={2}
        onChange={(v) => onEdit(draft.message_id, 'ticket_summary', v)}
        mono={false}
      />
      <EditableBlock
        label="Description"
        value={edits.ticket_description ?? draft.ticket_description ?? ''}
        rows={6}
        onChange={(v) => onEdit(draft.message_id, 'ticket_description', v)}
      />
    </div>
  )
}

interface EditableBlockProps {
  label: string
  value: string
  rows: number
  onChange: (v: string) => void
  mono?: boolean
}

function EditableBlock({ label, value, rows, onChange, mono = true }: EditableBlockProps) {
  return (
    <div className="px-5 pt-2 pb-3">
      <label className="block">
        <span className="mb-1 block text-[10px] uppercase tracking-[0.22em] text-stone-600">
          {label}
        </span>
        <textarea
          value={value}
          rows={rows}
          onChange={(e) => onChange(e.target.value)}
          className={`block w-full resize-y rounded-md border border-stone-800 bg-stone-950/60 px-3 py-2 text-stone-200 placeholder:text-stone-600 focus:border-brand/60 focus:outline-none focus:ring-1 focus:ring-brand/30 ${
            mono ? 'font-mono text-[12px] leading-relaxed' : 'text-sm leading-relaxed'
          }`}
        />
      </label>
    </div>
  )
}

// --- Reasoning (collapsed detail) -----------------------------------------

interface ReasoningProps {
  draft: Draft
  expanded: boolean
  onToggle: () => void
}

function Reasoning({ draft, expanded, onToggle }: ReasoningProps) {
  if (!draft.reasoning && !draft.confirmation_text) return null
  return (
    <div className="border-t border-stone-800/80 bg-stone-950/40 px-5 py-2">
      <button
        type="button"
        onClick={onToggle}
        className="flex w-full items-center justify-between text-left text-[10px] uppercase tracking-[0.22em] text-stone-500 transition hover:text-stone-300"
      >
        <span>{expanded ? 'Hide reasoning' : 'Agent reasoning & confirmation'}</span>
        <span className="font-mono">{expanded ? '−' : '+'}</span>
      </button>
      {expanded && (
        <div className="mt-2 space-y-2 text-xs text-stone-400">
          {draft.reasoning && (
            <div>
              <div className="text-[10px] uppercase tracking-[0.22em] text-stone-600">
                Reasoning
              </div>
              <div className="mt-0.5 leading-relaxed">{draft.reasoning}</div>
            </div>
          )}
          {draft.confirmation_text && (
            <div>
              <div className="text-[10px] uppercase tracking-[0.22em] text-stone-600">
                Will reply on Teams
              </div>
              <div className="mt-0.5 font-mono leading-relaxed text-stone-300">
                “{draft.confirmation_text}”
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  )
}

