export type Decision = 'create' | 'update' | 'skip'

export interface Draft {
  message_id: string
  sender: string
  raw_message: string

  is_feature_request: boolean
  skip_reason: string | null

  client_name: string | null
  arr: string | null
  hubspot_company_id: string | null

  decision: Decision
  matching_jira_key: string | null
  matching_jira_summary: string | null

  ticket_summary: string | null
  ticket_description: string | null

  comment_body: string | null

  confirmation_text: string | null
  reasoning: string
}

export interface PipelineRun {
  drafts: Draft[]
  total: number
  elapsed_seconds: number
  llm_calls: number
  prompt_tokens: number
  completion_tokens: number
  total_tokens: number
  estimated_cost_usd: number
  model: string
}

export interface CommitResult {
  decision: 'create' | 'update'
  jira_key: string
  confirmation_sent: string
}

export type RowStatus = 'idle' | 'committing' | 'done' | 'failed'

export interface RowState {
  status: RowStatus
  result: CommitResult | null
  error: string | null
}
