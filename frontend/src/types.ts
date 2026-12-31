export type Bank = 'BankA' | 'BankB'
export type PartyIds = Record<Bank | 'BondIssuer' | 'CashIssuer', string>
export type TradeStatus = 'PENDING_APPROVAL' | 'SETTLED' | 'REJECTED' | 'WITHDRAWN'
export type TradeAction = 'approve' | 'reject' | 'withdraw'
export type ScenarioId = 'ready' | 'pending' | 'multiple' | 'settled' | 'rejected' | 'insufficient' | 'withdrawn'
export type ErrorCode = 'E_INSUFFICIENT_FUNDS' | 'E_UNAUTHORIZED' | 'E_TRADE_NOT_PENDING' | 'E_DUPLICATE_REQUEST' | 'E_REQUEST_IN_PROGRESS' | 'E_LEDGER_ERROR' | 'E_WRONG_ASSET' | 'E_ASSET_LOCKED'

export interface Holding {
  contractId: string
  instrument: 'MOCK-BOND' | 'MOCK-CASH'
  issuer: string
  owner: string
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
  trades: Trade[]
  selectedTradeId: string | null
  bondReservations: Record<string, string>
  holdings: Record<Bank, Holding[]>
  auditEvents: AuditEvent[]
  feeEstimate: FeeEstimate
  lastError: ApiError | null
  lastErrorTradeId: string | null
}

export interface MockFixture {
  defaultScenario: ScenarioId
  defaultBank: Bank
  exampleActionTime: string
  scenarios: Scenario[]
  pendingExamples: { tradeId: string; bondHoldingId: string; quantity: string; cashAmount: string; createdAt: string }[]
  seed: MockState
}

// A frontend view model. The HTTP adapter maps exact known party IDs to UI aliases.
export interface DashboardData {
  bank: Bank
  partyIds?: PartyIds
  holdings: Holding[]
  trade: Trade | null
  pendingTrades: Trade[]
  trades?: Trade[]
  auditEvents: AuditEvent[]
  feeEstimate: FeeEstimate | null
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

// A transport failure has an unknown outcome; retry with the original key.
export type ActionFeedback = ActionResult & { retrySameRequest?: boolean }
export type DecisionRequest = Omit<ActionCommand, 'bank'>

// Matches the implemented POST /api/trades request. Seller comes from identity,
// not from this body. bondHoldingId selects a whole holding in the current API.
export interface ProposalRequest {
  tradeId?: string
  buyer: Bank
  bondHoldingId: string
  bondLeg: { instrument: 'MOCK-BOND'; issuer: string; quantity: string }
  cashLeg: { instrument: 'MOCK-CASH'; issuer: string; amount: string }
}

export interface ProposalCommand {
  bank: Bank
  requestId: string
  request: ProposalRequest
}

export type ProposalResult =
  | { ok: true; trade: Trade; replayed: boolean }
  | { ok: false; error: ApiError }

// A failed identity read says nothing about an earlier attempt with the same key.
export type ProposalFeedback = ProposalResult & { retrySameRequest?: boolean; beforeSubmit?: boolean }

export interface DashboardApi {
  load(bank: Bank, signal?: AbortSignal, tradeId?: string | null): Promise<DashboardData>
  act(command: ActionCommand, signal?: AbortSignal): Promise<ActionFeedback>
  propose(command: ProposalCommand, signal?: AbortSignal): Promise<ProposalFeedback>
}
