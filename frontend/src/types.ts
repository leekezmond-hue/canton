export type Bank = 'BankA' | 'BankB'
export type TradeStatus = 'PENDING_APPROVAL' | 'SETTLED' | 'REJECTED' | 'WITHDRAWN'
export type TradeAction = 'approve' | 'reject' | 'withdraw'
export type ScenarioId = 'pending' | 'settled' | 'rejected' | 'insufficient' | 'withdrawn'
export type ErrorCode = 'E_INSUFFICIENT_FUNDS' | 'E_UNAUTHORIZED' | 'E_TRADE_NOT_PENDING' | 'E_DUPLICATE_REQUEST' | 'E_LEDGER_ERROR'

export interface Holding {
  contractId: string
  instrument: 'MOCK-BOND' | 'MOCK-CASH'
  issuer: string
  amount: string
  locked: boolean
}

export interface Trade {
  tradeId: string
  seller: Bank
  buyer: Bank
  bondLeg: { instrument: 'MOCK-BOND'; issuer: string; quantity: string }
  cashLeg: { instrument: 'MOCK-CASH'; issuer: string; amount: string }
  unitPrice: string
  status: TradeStatus
  proposalId: string
  createdAt: string
  settledAt: string | null
}

export interface AuditEvent {
  id: string
  tradeId: string
  actor: Bank
  action: 'PROPOSE' | 'VIEW' | 'APPROVE' | 'REJECT' | 'WITHDRAW'
  outcome: 'OK' | ErrorCode
  at: string
  detail: { message?: string; reason?: string }
}

export interface FeeEstimate {
  txCount: number
  trafficBytes: number
  feeUsd: string
  ccBurned: string
  ccRewarded: string
  netCc: string
  calibrated: boolean
  assumptionsDate: string
  assumptions: string
  scope: string
}

export interface ApiError {
  status: 'FAILED'
  errorCode: ErrorCode
  message: string
}

export interface Scenario {
  id: ScenarioId
  label: string
  buyerStartingCash: string
  initialAction: TradeAction | null
}

export interface MockState {
  trade: Trade
  holdings: Record<Bank, Holding[]>
  auditEvents: AuditEvent[]
  feeEstimate: FeeEstimate
  lastError: ApiError | null
}

export interface MockFixture {
  defaultScenario: ScenarioId
  defaultBank: Bank
  exampleActionTime: string
  scenarios: Scenario[]
  seed: MockState
}

// A frontend view model. A future HTTP adapter can compose it from /api/* reads.
export interface DashboardData {
  bank: Bank
  holdings: Holding[]
  trade: Trade
  auditEvents: AuditEvent[]
  feeEstimate: FeeEstimate
  lastError: ApiError | null
}

export interface ActionCommand {
  bank: Bank
  tradeId: string
  action: TradeAction
  requestId: string
  reason?: string
}

export type ActionResult =
  | { ok: true; tradeId: string; status: TradeStatus; replayed: boolean }
  | { ok: false; error: ApiError }

export interface DashboardApi {
  load(bank: Bank, signal?: AbortSignal): Promise<DashboardData>
  act(command: ActionCommand, signal?: AbortSignal): Promise<ActionResult>
}
