import type { CommitResult, Draft, PipelineRun } from '../types'

// Resolve the API base:
// 1. If VITE_API_URL is set (local dev, backend on a different origin), use it.
// 2. Otherwise, call the backend through the same origin as the frontend.
//    Vite's BASE_URL always ends with a trailing slash (e.g. "/" or
//    "/projects/signaldesk/"), so stripping it and appending the path
//    gives us /api/... or /projects/signaldesk/api/...
function resolveApiBase(): string {
  const override = import.meta.env.VITE_API_URL as string | undefined
  if (override) return override.replace(/\/+$/, '')
  const base = (import.meta.env.BASE_URL ?? '/').replace(/\/+$/, '')
  return base
}

const API_BASE = resolveApiBase()

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(`${API_BASE}${path}`, {
    method: init?.method ?? 'POST',
    headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
    body: init?.body,
  })
  if (!res.ok) {
    let detail = res.statusText
    try {
      const body = (await res.json()) as { detail?: string }
      if (body.detail) detail = body.detail
    } catch {
      // non-JSON error body
    }
    throw new Error(`HTTP ${res.status}: ${detail}`)
  }
  return (await res.json()) as T
}

export interface Health {
  status: string
  llm_provider: string
  llm_model: string
}

export function getHealth(): Promise<Health> {
  return request<Health>('/health', { method: 'GET', body: undefined })
}

export function processMessages(top: number): Promise<PipelineRun> {
  return request<PipelineRun>('/api/agent/process-messages', {
    body: JSON.stringify({ top }),
  })
}

export function commitDraft(draft: Draft): Promise<CommitResult> {
  return request<CommitResult>('/api/agent/commit', {
    body: JSON.stringify({ draft }),
  })
}
