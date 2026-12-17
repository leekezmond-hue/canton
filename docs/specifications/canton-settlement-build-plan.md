# Canton Settlement Demo Build Plan

> Source: team-provided 27-page PDF. This is a faithful text/layout extraction for repository reference. Tables are preserved as monospaced text; review the original PDF for visual diagrams and complex layouts.

## Contents

- Settlement scenario, scope and failure cases (F1–F6)
- Tech stack, workflow and contract model
- I/O specification (Section 6, pages 19–25)
- Roles, decisions and sources

## Original PDF — page 1

```text
🏦
Canton Settlement Demo Build Plan
 1. What a settlement scenario is
 2. Evaluation of the scope so far
     What is clear
     Open items vs the master doc
     What the build has to prove
 3. Settlement scenario (team version)
     Bank A sells 100 mock bonds to Bank B for 500 units of cash
     Parties
     Trade terms (simulated)
     Happy path, step by step
     Failure cases (needed for the "rejected settlement examples" deliverable)
 4. Tech stack (team decision)
     Stack
     How the pieces fit
     Setup commands (draft for the setup guide)
     Proposed repo layout
 5. Workflow
     Components and what each one does
     End-to-end sequence (happy path)
     Settlement status state machine
     Contract model (who signs what)
     Where the network is needed (and where it is not)
     The fee meter: linking the workflow to token demand
 6. I/O specification
     6.1 Backend REST API (FastAPI)
     6.2 Ledger-side calls (JSON Ledger API v2)
     6.3 PostgreSQL schema
     6.4 Output files (deliverables)
 7. Roles and timeline
     Role split (from the master doc)
```

## Original PDF — page 2

```text
  8. Decisions
  Sources

  TL;DR. Aligned with the team's master doc (9 Dec). Bank A sells 100 mock bonds to Bank B
  for 500 units of simulated cash. When Bank B approves, both legs settle in one atomic Canton
  transaction, or nothing moves. The stack is Daml on a local Canton node, a Python + FastAPI
  backend, a React + TypeScript dashboard and PostgreSQL. Six scripted failure cases
  demonstrate the team's security features. Every ledger step is logged in PostgreSQL with an
  estimate of the Global Synchronizer fee, the Canton Coin (CC) it would burn and the rewards
  that would flow back. That log is the bridge to the research question.

1. What a settlement scenario is
Settlement is the moment a trade actually completes: the seller hands over the asset and the buyer
hands over the money. Agreeing a trade ("I'll sell you 100 bonds for 500 dollars") is a different step
from settling it. In traditional markets these happen at different times (for example T+1), and the gap
is where risk lives: one side can deliver and the other can fail to pay.
Delivery versus Payment (DvP) is the rule that the asset moves if and only if the payment moves.
On Canton both legs are written into one atomic ledger transaction, so a half-settled trade cannot
exist. The opposite is Free of Payment (FOP), where one asset moves with nothing coming back
in the same step.
A settlement scenario is the concrete, scripted story our demo runs. It pins down:
     Who the parties are and what role each plays (seller, buyer, asset issuers)
     What is exchanged: instruments, quantities, prices
     How: the ordered steps, who acts at each step and what is written to the ledger
     Outcomes: the expected result for the happy path and for each failure path, with the records
     each one produces
Think of it as a user story and a test case at the same time. Once the scenario is fixed, the Daml
contracts, the API, the UI, the sample records and the research exhibit all follow from it, which is
why the brief asks for it before anything is coded.

2. Evaluation of the scope so far
What is clear
   Deliverables (from the allocation doc): a runnable mock settlement demo using simulated
   transactions, with sample records, completed and rejected settlement examples with logs, and a
```

## Original PDF — page 3

```text
     setup guide, due 31 Dec.
     What the demo must show: the steps between two parties, where the network is needed, and
     the link between a useful workflow, network demand and token value, including where that
     link may be weak.
     Constraints: simulated funds only; date all data; explain whether a blockchain is needed.
     The demo must actually run on Canton
     Team decisions in the master doc: roles, tech stack (Daml, local Canton, Python + FastAPI,
     React + TypeScript, PostgreSQL), the bond-for-cash scenario, the four-step workflow and the
     security features to build.
Open items vs the master doc
 #        Open item                        Why it matters                                        Where this
                                                                                                 page
                                                                                                 covers it
 1        The I/O specification is still   Backend and frontend can't build against each         Section 6
          empty                            other without it
 2        The token-value link is          The brief requires it; without it the build answers   Section 5,
          missing (no fees, Canton         only half the question. Data/Integration owns it      fee meter
          Coin or network demand)
 3        No asset issuer is defined       A Daml holding needs an issuer to sign it. Who        Section 3
                                           issues the bonds and cash also decides how
                                           strong the "is a blockchain needed" case is
 4        "Local Canton development dpm sandbox has no fees; LocalNet shows real                 Section 4
          environment" doesn't say  fees but needs 16 GB RAM, 4 cores and 50 GB
          which one                 disk
 5        Python has no Daml code          Contract payloads must be typed by hand and           Section 4
          generator                        kept in sync with the templates
 6        The backend can act for          On the sandbox the FastAPI user can submit as         Sections 5
          every bank                       any party, so backend auth is the real gate. True     and 6
                                           separation needs one Ledger API user per bank

What the build has to prove
 1. One settlement can be completed between two institutions, atomically, with an auditable record.
 2. Bad settlements are rejected cleanly and nothing is left half-done.
```

## Original PDF — page 4

```text
 3. We can point at the exact steps that need a shared network, and say what a plain database
    could do instead.
 4. We can put numbers on the token demand one settlement creates, and show where that number
    does not scale with the value settled.

3. Settlement scenario (team version)
Bank A sells 100 mock bonds to Bank B for 500 units of cash
This is Taehun's scenario from the master doc. Bank A proposes, Bank B reviews and approves or
rejects, and on approval the backend submits one Canton transaction that swaps the bonds and the
cash together. No separate settlement agent is needed: Bank B's approval is the settlement.
Parties
 Party          Real-world analogue               Role in the scenario
 (Daml)
 BankA          Bank selling bonds                Proposes the trade, delivers 100 BOND, receives 500
                                                  CASH
 BankB          Bank buying bonds                 Approves or rejects, delivers 500 CASH, receives 100
                                                  BOND
 BondIssuer     Custodian or tokenization agent   Issues MOCK-BOND and co-signs every bond holding
 CashIssuer     Settlement bank or stablecoin     Issues MOCK-CASH and co-signs every cash holding
                issuer

Two issuers rather than one is deliberate. With a single issuer for both assets, that issuer could
settle the trade in its own database, and the case for a shared ledger gets weaker (see section 5).
Merging them into one Issuer party is fine if the team wants it simpler.
Trade terms (simulated)
 Field                                    Value
 Trade ID                                  TRADE-2026-12-001

 Asset                                    100 units of MOCK-BOND
 Price                                    500 units of MOCK-CASH in total (5 per bond)
 Starting balances, happy path            BankA: 100 BOND, 0 CASH. BankB: 500 CASH
```

## Original PDF — page 5

```text
 Field                                      Value
 Starting balances, F2 variant              BankB: 400 CASH

Happy path, step by step
 Step     Actor      Ledger action                              Ledger    Result
                                                                tx?
 0        Setup      Allocate parties, upload DAR,              Yes       Balances exist
          script     issuers issue starting holdings            (setup)
 1        BankA      Exercise ProposeTrade on its               Yes (tx   Bonds reserved for this trade,
                     bond holding                               1)        TradeProposal created, status
                                                                          PENDING_APPROVAL
 2        BankB      Reviews the pending trade in the           No        —
                     dashboard                                  (read)
 3        BankB      Exercise Accept with a cash                Yes (tx   BOND moves to BankB and CASH to
                     holding                                    2)        BankA in one transaction,
                                                                          SettlementRecord created, status
                                                                          SETTLED
 4        Backen Write the audit and transaction-    No (off-             Audit trail and CSV updated
          d      log rows with the fee estimate; the ledger)
                 frontend shows updated holdings

Failure cases (needed for the "rejected settlement examples" deliverable)
Each one demonstrates a security feature from Kezmond's list in the master doc.
 ID       Trigger                  What happens                               Final status       Team
                                                                              and code           security
                                                                                                 feature
                                                                                                 shown
 F1       BankB rejects the        Proposal archived, bonds unlocked          REJECTED           —
          proposal
 F2       BankB holds only    Accept fails its funds check, so the            Attempt            Atomic
          400 CASH (Taehun's whole transaction is rejected and                FAILED,            settlement
          example)           holdings are unchanged. The                      E_INSUFFICIEN
                             proposal stays pending                           T_FUNDS
```

## Original PDF — page 6

```text
 ID       Trigger                 What happens                          Final status    Team
                                                                        and code        security
                                                                                        feature
                                                                                        shown
 F3       BankA withdraws         Proposal archived, bonds unlocked     WITHDRAWN       —
          before approval
 F4       BankA tries to        Backend returns 403 because the         E_UNAUTHORIZE   Party-based
          approve its own trade token belongs to BankA; the Daml        D , nothing     authorisation
          as BankB              controller check would also reject it   changes
 F5       BankB's approve         The second request returns the        E_DUPLICATE_R   Duplicate
          request is sent twice   stored result; Canton also            EQUEST , no     transaction
                                  deduplicates the same command ID      second          protection
                                                                        settlement
 F6       BankA tries to use       ProposeTrade fails because the       E_ASSET_LOCKE   Atomic
          the same reserved       holding is locked                     D               settlement,
          bonds in a second                                                             no double
          proposal                                                                      spend

Two more features from the list are demonstrated rather than tested: transaction privacy (a bank
that isn't party to the trade sees none of its contracts) and the audit trail (every request lands in
 audit_events , and the dashboard shows who proposed, approved and can see each contract).

F2 is the most important demo moment: it shows atomicity. Nobody ends up having delivered
without being paid.
```

## Original PDF — page 7

```text
  flowchart TD
    S([BankA proposes 100 BOND for 500 CASH]) --> Q0{Bonds free and enough?}
    Q0 -- No --> F6[F6 rejected E_ASSET_LOCKED]
    Q0 -- Yes --> P[PENDING_APPROVAL<br/>bonds reserved]
    P --> Q1{Caller is BankB?}
    Q1 -- No --> F4[F4 rejected E_UNAUTHORIZED<br/>nothing changes]
    Q1 -- Yes --> Q2{Approve or reject?}
    Q2 -- Reject --> F1[F1 REJECTED<br/>bonds unlocked]
    Q2 -- Approve --> Q3{Same request already processed?}
    Q3 -- Yes --> F5[F5 E_DUPLICATE_REQUEST<br/>original result returned]
    Q3 -- No --> Q4{BankB has 500 CASH?}
    Q4 -- No --> F2[F2 FAILED E_INSUFFICIENT_FUNDS<br/>holdings unchanged]
    Q4 -- Yes --> OK([SETTLED atomically])
    classDef bad fill:#fde2e2,stroke:#c0392b,color:#000
    classDef good fill:#dff5e1,stroke:#27ae60,color:#000
    class F1,F2,F4,F5,F6 bad
    class OK good



4. Tech stack (team decision)
Stack
 Layer        Choice                      Notes                                        Alternative
                                                                                       considered
 Smart        Daml (Daml SDK 3.x; pin     The contract language Canton runs; privacy   None; required
 contracts    the version dpm install     and authorization are built into the model   by Canton
              latest gives on day 1 in
               daml.yaml )

 Toolchain dpm (Digital Asset Package Replaces the old daml assistant, which is        daml CLI
           Manager)                   removed from SDK 3.5                             (deprecated)
 Local        dpm sandbox --json-api-     A single Canton node, 4–8 GB RAM, same       LocalNet from
 Canton       port 7575 for development   Ledger API as real validators. Has no fees   day 1 (too
 environm                                 or Canton Coin                               heavy for most
 ent                                                                                   laptops)
 Fee          cn-quickstart LocalNet      Used only to measure real traffic and CC     DevNet
 calibratio                               burn per step; one member with 16 GB+        (needs
 n only                                   RAM runs it                                  onboarding,
                                                                                       out of scope)
```

## Original PDF — page 8

```text
Layer      Choice                        Notes                                          Alternative
                                                                                        considered
Contract   Daml Script via dpm test      Tests the happy path and F1–F6 at contract     —
tests                                    level, with coverage
Backend    Python 3.11+ and              Daml's code generator targets Java and       TypeScript
           FastAPI, calling the JSON     JavaScript/TypeScript only, so the Pydantic backend with
           Ledger API v2 with httpx;     models for the 4 templates are hand-written. dpm codegen-
           request and contract models   Whoever changes a template updates its       js types
           in Pydantic                   model in the same PR
Frontend   React + TypeScript (Vite)     One dashboard: both banks' holdings, trade     Plain HTML
                                         details, approve/reject, settlement status,    will do I guess
                                         audit trail, fee meter. Built on sample JSON
                                         first, then wired to the API
Database   PostgreSQL 16 (Docker),       Holds trades, the audit trail, idempotency   PQS
           SQLAlchemy or psycopg         keys and the transaction log; CSV export for
                                         the research side
Backend    pytest                        API tests for F1–F6 against a running          —
tests                                    sandbox; unit tests for the fee model
Research   CSV into Google Sheets or     Dex can build the quantitative exhibit         —
analysis   a Python notebook             without running the stack
Docs and   Markdown and Mermaid in       Diagrams render on GitHub                      —
diagrams   the repo docs/ folder
Repo and Optional GitHub Action          Catches broken contracts                       —
CI       running dpm build , dpm
         test and pytest
```

## Original PDF — page 9

```text
How the pieces fit
  flowchart TB
    subgraph Client["Browser"]
      UI["React + TypeScript dashboard<br/>holdings, trade details,<br/>approve
  and reject, status, fee meter"]
    end
    subgraph App["Backend (Python + FastAPI)"]
      API["REST API /api/*<br/>auth, idempotency"]
      LC["Ledger client<br/>httpx + Pydantic models"]
      LOG["Audit and tx logger<br/>fee model"]
    end
    DB[("PostgreSQL<br/>trades, audit_events,<br/>idempotency_keys,
  transaction_log")]
    subgraph Ledger["Canton node (dpm sandbox)"]
      JSON["JSON Ledger API v2<br/>port 7575"]
      P["Participant node<br/>hosts BankA, BankB,<br/>BondIssuer, CashIssuer"]
      SYNC["Local synchronizer<br/>sequencer + mediator"]
    end
    UI -->|HTTP JSON + bearer token| API
    API --> LC
    LC -->|commands| JSON
    JSON --> P
    P <-->|encrypted views and<br/>confirmations| SYNC
    JSON -->|update stream| LOG
    API --> DB
    LOG --> DB
    DB -->|CSV / JSON export| R["Research exhibit<br/>(Dex)"]
```

## Original PDF — page 10

```text
Setup commands (draft for the setup guide)
  # 1. Install dpm (see docs.canton.network/sdks-tools/cli-tools/dpm), then the
  SDK
  dpm install latest
  dpm version --active

  # 2. Build and test the contracts
  cd daml && dpm build && dpm test

  # 3. Run a local Canton node with the JSON Ledger API and our DAR loaded
  dpm sandbox --json-api-port 7575 --dar .daml/dist/canton-settlement-0.1.0.dar

  # 4. PostgreSQL
  cd .. && docker compose up -d db         # postgres:16 on localhost:5432

  # 5. Backend
  cd backend
  python -m venv .venv && source .venv/bin/activate
  pip install -r requirements.txt        # fastapi, uvicorn, httpx, pydantic,
  sqlalchemy, psycopg
  uvicorn app.main:app --reload --port 8000

  # 6. Frontend
  cd ../frontend && npm install && npm run dev     # http://localhost:5173

  # 7. Load the demo scenario
  curl -X POST localhost:8000/api/setup -H 'content-type: application/json' -d
  '{"scenario":"happy-path"}'
```

## Original PDF — page 11

```text
Proposed repo layout
  canton/
    daml/                Daml contracts and Daml Script tests (daml.yaml,
  Settlement.daml, Test.daml)
    backend/app/         main.py, auth.py, ledger_client.py, models.py, audit.py,
  fee_model.py
    backend/tests/       pytest suites for F1-F6 and the fee model
    db/migrations/       SQL schema (section 6.3)
    frontend/            React + TypeScript dashboard
    scripts/             setup.py (parties, balances)
    samples/             Exported sample records: settlements.json,
  transaction_log.csv
    docs/                This plan, diagrams, setup guide, I/O spec
    docker-compose.yml PostgreSQL (and optionally the backend)



5. Workflow
Components and what each one does
 Component            Responsibility                                            Does NOT do
 Frontend             Logs in as BankA or BankB; shows holdings, trade          Hold keys or talk to the
                      details, approve/reject buttons, settlement status, the   ledger directly
                      audit trail and the fee meter
 Backend: API and Maps each bearer token to one bank's party, checks            Decide whether a
 auth             that bank may do the action, enforces idempotency             settlement is valid (the
                  keys, turns requests into Daml commands                       contracts do that)
 Backend: ledger      Submits commands to the JSON Ledger API as the            Store state of its own
 client               right party and reads active contracts
 Backend: audit     Writes an audit row per request and a log row per ledger Change ledger state
 and tx logger, fee transaction, with estimated traffic bytes, USD fee, CC
 model              burned and CC rewards
 PostgreSQL           Trades, audit trail, idempotency keys, transaction log    Act as the source of
                                                                                truth for holdings (the
                                                                                ledger is)
 Daml contracts       The rules: who must sign, the funds check, the bond       UI or reporting
                      lock, the atomic two-leg swap
```

## Original PDF — page 12

```text
Component          Responsibility                                            Does NOT do
Participant node   Hosts parties, stores the contracts each party can see,   See other parties'
                   validates and confirms transactions for its parties       private data
Synchronizer       Orders encrypted messages between participants and        See contract contents (it
(sequencer +       collects confirmations so all stakeholders commit the     only routes encrypted
mediator)          same result                                               views)
Issuers            Issue holdings and co-sign every holding of their         Trade
(BondIssuer,       instrument
CashIssuer)
```

## Original PDF — page 13

```text
End-to-end sequence (happy path)
  sequenceDiagram
    autonumber
    actor A as BankA
    actor B as BankB
    participant FE as React dashboard
    participant BE as FastAPI backend
    participant DB as PostgreSQL
    participant L as Canton ledger
    Note over BE,L: Setup - allocate parties, upload DAR,<br/>BondIssuer issues
  100 BOND to BankA, CashIssuer issues 500 CASH to BankB
    A->>FE: propose 100 BOND for 500 CASH
    FE->>BE: POST /api/trades (token A, Idempotency-Key)
    BE->>BE: token A maps to BankA
    BE->>L: exercise ProposeTrade on BankA bond holding
    L-->>BE: tx 1 - bonds reserved, TradeProposal created
    BE->>DB: trade PENDING_APPROVAL, audit row, tx log row
    B->>FE: open pending trades
    FE->>BE: GET /api/trades?status=PENDING_APPROVAL (token B)
    B->>FE: approve
    FE->>BE: POST /api/trades/id/approve (token B, Idempotency-Key)
    BE->>DB: check the idempotency key is new
    BE->>L: exercise Accept with BankB cash holding
    Note over L: ONE atomic transaction - bonds and cash move together or not at
  all
    L-->>BE: tx 2 - new holdings and SettlementRecord
    BE->>DB: trade SETTLED, audit row, tx log row with fee estimate
    BE-->>FE: SettlementResult
    FE-->>A: SETTLED, updated holdings
    FE-->>B: SETTLED, updated holdings
```

## Original PDF — page 14

```text
Settlement status state machine
  stateDiagram-v2
    [*] --> PENDING_APPROVAL: BankA proposes
    PENDING_APPROVAL --> SETTLED: BankB approves, swap commits
    PENDING_APPROVAL --> REJECTED: BankB rejects
    PENDING_APPROVAL --> WITHDRAWN: BankA withdraws
    SETTLED --> [*]
    REJECTED --> [*]
    WITHDRAWN --> [*]
    note left of PENDING_APPROVAL
      A failed approval (F2) is logged
      and the trade stays pending
    end note


Contract model (who signs what)
  flowchart TB
    H1["Holding MOCK-BOND<br/>signatories: BondIssuer, BankA"] -- "ProposeTrade
  (BankA)" --> H1L["Holding MOCK-BOND, reserved<br/>observer: BankB"]
    H1 -- "ProposeTrade (BankA)" --> TP["TradeProposal<br/>signatory:
  BankA<br/>observer: BankB"]
    TP -- "Accept (BankB), one transaction" -->
  SR["SettlementRecord<br/>signatories: BankA, BankB"]
    TP -. "SettleTransfer on both holdings" .-> H1L
    H1L -- "SettleTransfer" --> H2["MOCK-BOND owned by BankB"]
    C1["Holding MOCK-CASH<br/>signatories: CashIssuer, BankB"] -- "SettleTransfer"
  --> C2["MOCK-CASH owned by BankA"]
    TP -- "Reject (BankB) or Withdraw (BankA)" --> H3["MOCK-BOND unlocked for
  BankA"]


Why the authorization works: Accept runs with the authority of BankA (signatory of the proposal)
and BankB (controller). SettleTransfer needs the current owner and the new owner, and both
banks are available inside Accept . Inside SettleTransfer we also hold the issuer's authority (a
signatory of the holding), which is enough to create the new owner's holding. ProposeTrade makes
BankB an observer of the reserved bonds, so BankB's node can see them when it submits Accept .
No bank can be moved without having signed something earlier.
```

## Original PDF — page 15

```text
-- Sketch only: Backend 1 finalises names and checks
template Holding
  with
    issuer : Party; owner : Party; instrument : Text; amount : Decimal
    lockedFor : Optional Text        -- tradeId this holding is reserved for
    observers : [Party]
  where
    signatory issuer, owner
    observer observers
    ensure amount > 0.0

    -- Seller reserves bonds for one trade and lets the buyer see them
    choice ProposeTrade : ContractId TradeProposal
      with tradeId : Text; buyer : Party; quantity : Decimal
           price : Decimal; cashInstrument : Text; cashIssuer : Party
      controller owner
      do assertMsg "E_ASSET_LOCKED" (isNone lockedFor)
         assertMsg "E_INSUFFICIENT_BONDS" (amount >= quantity)
         bondCid <- create this with lockedFor = Some tradeId; observers =
[buyer]
         create TradeProposal with seller = owner; buyer; tradeId; bondCid;
quantity; price; cashInstrument; cashIssuer

     -- Moves part of a holding; old and new owner must both authorise
     choice SettleTransfer : ContractId Holding
       with newOwner : Party; qty : Decimal
       controller owner, newOwner
       do assertMsg "E_INSUFFICIENT_FUNDS" (amount >= qty)
          when (amount > qty) $ void $
            create this with amount = amount - qty; lockedFor = None; observers =
[]
         create this with owner = newOwner; amount = qty; lockedFor = None;
observers = []

     choice Unlock : ContractId Holding
       controller owner
       do create this with lockedFor = None; observers = []

template TradeProposal
  with
```

## Original PDF — page 16

```text
       tradeId : Text; seller : Party; buyer : Party
       bondCid : ContractId Holding; quantity : Decimal
       price : Decimal; cashInstrument : Text; cashIssuer : Party
     where
       signatory seller
       observer buyer

      -- BankB approves: both legs move in ONE transaction, or nothing moves
      choice Accept : ContractId SettlementRecord
        with cashCid : ContractId Holding
        controller buyer
        do cash <- fetch cashCid
           assertMsg "E_WRONG_ASSET" (cash.owner == buyer && cash.instrument ==
  cashInstrument && cash.issuer == cashIssuer)
           assertMsg "E_INSUFFICIENT_FUNDS" (cash.amount >= price)
           exercise bondCid SettleTransfer with newOwner = buyer; qty = quantity
           exercise cashCid SettleTransfer with newOwner = seller; qty = price
           now <- getTime
           create SettlementRecord with tradeId; seller; buyer; quantity; price;
  settledAt = now

        choice Reject : ContractId Holding
          with reason : Text
          controller buyer
          do exercise bondCid Unlock

        choice Withdraw : ContractId Holding
          controller seller
          do exercise bondCid Unlock


Where the network is needed (and where it is not)
This table is the build's answer to "explain whether blockchain is needed". It should go into the
research note almost as is.
 Step                   Needs the            Who must       Could a normal database do it?
                        shared ledger?       confirm
 Trade capture          Helpful, not         BankA,         Yes. Trading venues already do this centrally
 (propose, approve,     essential            BankB
 reject)
```

## Original PDF — page 17

```text
 Step                  Needs the              Who must       Could a normal database do it?
                       shared ledger?         confirm
 Issuing holdings      Yes, if the asset is   Issuer,        Only if every firm trusts one central registry
                       to be usable           owner          operator
                       outside one firm
 Reserving the bonds Partly                   BondIssuer     Partly: a custodian can earmark assets, but
                                              , BankA        only inside its own books
 Atomic bond-for-      Yes, this is the       Both           Only with a trusted central party holding both
 cash swap across      core value             issuers,       assets, which is what central securities
 two issuers                                  both banks     depositories and settlement banks are today
 Privacy (each party   Yes, Canton-           —              Yes, a private database also hides data, but
 sees only its part)   specific                              then there is no shared truth
 Auth, idempotency,    No                     —              Yes, and it is done off-ledger in FastAPI and
 audit trail, fee                                            PostgreSQL
 estimates, UI

With a single issuer for both assets, that issuer's own database could do the swap, so the "core
value" row gets much weaker. That is the main reason section 3 uses two issuers.
The fee meter: linking the workflow to token demand
This is the Data/Integration part of the build, and the piece the master doc doesn't have yet.
Burn. On the Global Synchronizer, participants pay for traffic beyond a free base rate by burning
Canton Coin. Fees are priced in USD and converted to CC at the current rate. The Canton docs'
sample configuration uses an extra-traffic price of 60 USD per MB, a free base rate of 400,000
bytes per 20-minute window, and a per-recipient delivery surcharge of 0.04% (a 1 MB message
to 10 recipients counts as 1,004,000 bytes). Treat these as parameters and check live values on
Scan before quoting them. (Corrected on 11 Dec 2026: this page first gave the surcharge as 0.4%
and the example as 1,040,000 bytes. The docs set readVsWriteScalingFactor to 4 basis points,
which is 0.04%.)
Rewards. The network also mints CC and pays it to apps that generate activity, so burn alone
overstates token demand. Since mid-January 2026, 62% of CC rewards go to application builders.
Only featured apps qualify (CIP-0078), and rewards are moving from on-ledger activity markers to
traffic-based rewards (CIP-0104). One dashboard showed rewards recovering about 74.8% of each
CC burned (12 Nov 2026). Our demo app is not featured, so its own reward ratio is 0. The 0.75 case
shows what a featured institutional app doing the same work would net.
For each logged transaction the fee model computes:
```

## Original PDF — page 18

```text
  traffic_bytes = est_message_bytes x (1 + recipients x 0.0004)
  billable_bytes = max(0, traffic_bytes - free_base_rate_remaining)
  fee_usd        = billable_bytes / 1,000,000 x extra_traffic_price_usd_per_mb
  cc_burned      = fee_usd / cc_price_usd
  cc_rewarded    = cc_burned x reward_recovery_ratio      (0 unless the app is
  featured)
  net_cc_demand = cc_burned - cc_rewarded


est_message_bytes cannot be read from a sandbox, so it starts as a labelled assumption (for
example 5 KB, 20 KB or 50 KB per transaction as low, base and high cases) and is calibrated on
LocalNet by comparing the validator's traffic balance before and after each step.
Illustrative only (base case, uncalibrated, free base rate already used up): 2 transactions × 20 KB,
with 3 and 4 recipients, is 40,056 bytes. That is about 2.40 USD of traffic, or about 35 CC at
0.068514 USD per CC (CoinGecko, 11 Dec 2026 02:11 UTC). For a featured app recovering 75%,
the net is about 9 CC. (Updated on 11 Dec 2026: this example first used 0.15 USD per CC, which
gave about 16 CC and a net of 4 CC. The USD fee is the same; a lower CC price means more CC
burned.) The figure is the same whether the 500 units of cash are worth 500 dollars or 500 million.

  flowchart TB
    W["Useful workflow<br/>bond-for-cash settlements"] --> T["Ledger
  transactions<br/>about 2 per settlement"]
    T --> B["Synchronizer traffic<br/>bytes x recipients"]
    B --> F["Fee in USD<br/>price per MB"]
    F --> C["CC burned<br/>USD fee / CC price"]
    C --> V["Net token demand<br/>burn minus rewards minted"]
    WL1["Weak link: fee depends on bytes,<br/>not on value settled"]:::weak -.-> F
    WL2["Weak link: free base-rate traffic<br/>can absorb low-volume
  users"]:::weak -.-> B
    WL3["Weak link: dedicated synchronizers<br/>historically paid licence fees,
  not CC burn"]:::weak -.-> T
    WL4["Weak link: fees fixed in USD, so a higher<br/>CC price means fewer CC
  burned"]:::weak -.-> C
    WL5["Weak link: reward minting<br/>can outpace burning"]:::weak -.-> V
    WL6["Weak link: featured apps earn back<br/>most of what they burn as
  rewards"]:::weak -.-> V
    classDef weak fill:#fde2e2,stroke:#c0392b,color:#000
```

## Original PDF — page 19

```text
These weak links are exactly what the brief means by "a finding that challenges the project's
marketing". Changing the fee model's parameters (volume, message size, CC price, reward ratio)
shows each one with numbers.

6. I/O specification
This fills the empty "Input/Output specification" section of the master doc.
6.1 Backend REST API (FastAPI)
All requests and responses are JSON. Every request carries Authorization: Bearer
&lt;token&gt; ; the setup script issues one demo token per bank, and the backend maps it to that
bank's party. Requests that change state also carry an Idempotency-Key header. FastAPI serves
the generated OpenAPI docs at /docs , which the frontend can build against.
 Method and path Caller          Input                       Output                         Ledger
                                                                                            effect
  POST                Dev only    { "scenario":              Party IDs, demo tokens,        Allocates
 /api/setup                      "happy-path" } or           starting holdings              parties, issues
                                  "insufficient-                                            holdings
                                 cash"

  GET /api/me         Any        —                           { "party": "BankA",            None (read)
                      bank                                   "partyId":
                                                             "BankA::1220..." }

  GET                 Any        —                           [{ "contractId",               None (read)
 /api/holdings        bank                                   "instrument", "amount",
                                                             "locked" }] for the caller
                                                             only
  POST                Seller     TradeRequest (below)        { "tradeId", "status":          ProposeTrad
 /api/trades                                                 "PENDING_APPROVAL",            e
                                                             "proposalId" }

  GET                 Any        Optional status             Trades the caller is a party to None (read)
 /api/trades?         bank
 status=PENDING_A
 PPROVAL

  GET                 Seller or —                            Trade details, status, audit   None (read)
 /api/trades/{tra     buyer                                  trail, which parties can see
 deId}                                                       each contract
```

## Original PDF — page 20

```text
 Method and path Caller        Input                          Output                          Ledger
                                                                                              effect
  POST              Buyer       { "cashHoldingId":            SettlementResult                Accept
 /api/trades/{tra              null } (backend
 deId}/approve                 picks one if null)
  POST              Buyer       { "reason": "price            { "status": "REJECTED"          Reject
 /api/trades/{tra              too high" }                    }
 deId}/reject

  POST              Seller     —                              { "status": "WITHDRAWN"         Withdraw
 /api/trades/{tra                                             }
 deId}/withdraw

  GET /api/audit?   Seller or Optional tradeId                Audit events (6.3)              None
 tradeId=...        buyer
  GET /api/logs?    Dev /      Optional tradeId               Transaction log rows (6.3)      None
 format=json or     researc
  csv               h
  GET               Dev /      Optional ccPrice ,             Totals: tx count, est. bytes,   None
 /api/metrics/fee   researc    bytesPerTx ,                   USD fee, CC burned, CC
 s                  h           rewardRatio                   rewarded, net

TradeRequest

     {
       "tradeId": "TRADE-2026-12-001",
       "buyer": "BankB",
       "bondLeg": { "instrument": "MOCK-BOND", "issuer": "BondIssuer", "quantity":
     "100" },
       "cashLeg": { "instrument": "MOCK-CASH", "issuer": "CashIssuer", "amount":
     "500" }
     }


The seller is taken from the token, never from the body, so a bank cannot propose on someone
else's behalf. Amounts are strings (Daml Decimal ) so nothing rounds money.
SettlementResult
```

## Original PDF — page 21

```text
  {
    "tradeId": "TRADE-2026-12-001",
    "status": "SETTLED",
    "updateId": "1220ab...",
    "offset": 57,
    "settledAt": "2026-12-14T14:05:12Z",
    "legs": [
      { "leg": "BOND", "from": "BankA", "to": "BankB", "instrument": "MOCK-BOND",
  "amount": "100" },
      { "leg": "CASH", "from": "BankB", "to": "BankA", "instrument": "MOCK-CASH",
  "amount": "500" }
    ],
    "feeEstimate": { "txCount": 2, "trafficBytes": 40056, "feeUsd": "2.40",
  "ccBurned": "35.08", "ccRewarded": "0", "netCc": "35.08", "assumptions":
  "bytesPerTx=20000, ccPrice=0.068514, rewardRatio=0, calibrated=false" }
  }


Error response (any endpoint)

  { "status": "FAILED", "errorCode": "E_INSUFFICIENT_FUNDS", "message": "BankB
  holds 400 MOCK-CASH, trade needs 500", "ledgerError": "DAML_INTERPRETATION_ERROR
  ..." }


 Error code        HTT    Meaning                                    Raised by
                   P
 E_INSUFFICIENT_   422    Buyer's cash holding is smaller than the   Accept assertion
 FUNDS                    price
 E_ASSET_LOCKED    409    Bonds are already reserved for another     ProposeTrade assertion
                          trade
 E_UNAUTHORIZED    403    Caller's bank may not do this action       Backend auth (and the Daml
                                                                     controller check)
 E_DUPLICATE_REQ   409    Idempotency key already used; the          Backend, plus Canton
 UEST                     stored result is returned                  command deduplication
 E_TRADE_NOT_PEN   409    Trade already settled, rejected or         Backend status check
 DING                     withdrawn
```

## Original PDF — page 22

```text
 Error code              HTT    Meaning                                     Raised by
                         P
  E_WRONG_ASSET          422    Cash holding is the wrong instrument,        Accept assertion
                                issuer or owner
  E_LEDGER_ERROR         502    Canton rejected or timed out for another    Ledger client
                                reason

6.2 Ledger-side calls (JSON Ledger API v2)
Confirm exact paths and payloads against the OpenAPI file every running node serves at
http://localhost:7575/docs/openapi .

 Purpose                                                      Endpoint
 Allocate a party                                             POST /v2/parties

 Create a user with act-as rights                             POST /v2/users

 Submit a create or exercise command and get the              POST /v2/commands/submit-and-wait-for-
 transaction back                                             transaction

 Read active contracts for a party                            POST /v2/state/active-contracts

 Current ledger offset                                        GET /v2/state/ledger-end

 Read committed updates (for the logger)                      POST /v2/updates (polling) or the WebSocket
                                                              stream

The backend uses the request's Idempotency-Key as the Canton commandId , so a retried
approval is deduplicated by the ledger as well as by PostgreSQL.
Example command body (BankB approves):
```

## Original PDF — page 23

```text
  {
      "commands": [{
        "ExerciseCommand": {
          "templateId": "#canton-settlement:Settlement:TradeProposal",
          "contractId": "00ab...",
          "choice": "Accept",
          "choiceArgument": { "cashCid": "00cd..." }
        }
      }],
      "commandId": "approve-7f3c2a9e-1b4d-4c1e-9f0a-2d6b8e5c4a11",
      "userId": "settlement-backend",
      "actAs": ["BankB::1220..."]
  }


6.3 PostgreSQL schema
transaction_log is the main output the research side consumes; audit_events backs the
dashboard's audit trail.
```

## Original PDF — page 24

```text
CREATE TABLE trades (
  trade_id          TEXT PRIMARY KEY,
  seller            TEXT NOT NULL,
  buyer             TEXT NOT NULL,
  instrument        TEXT NOT NULL,
  quantity          NUMERIC(28,10) NOT NULL,
  price             NUMERIC(28,10) NOT NULL,
  status            TEXT NOT NULL CHECK (status IN
                      ('PENDING_APPROVAL','SETTLED','REJECTED','WITHDRAWN')),
  proposal_cid      TEXT,
  settle_update_id TEXT,
  created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
  settled_at        TIMESTAMPTZ
);

CREATE TABLE audit_events (
  id          BIGSERIAL PRIMARY KEY,
  trade_id    TEXT REFERENCES trades(trade_id),
  actor       TEXT NOT NULL,          -- bank that made the request
  action      TEXT NOT NULL,          -- PROPOSE, APPROVE, REJECT, WITHDRAW,
VIEW
  outcome     TEXT NOT NULL,          -- OK or an error code
  detail      JSONB,
  at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE idempotency_keys (
  key         TEXT PRIMARY KEY,
  party       TEXT NOT NULL,
  endpoint    TEXT NOT NULL,
  response    JSONB,
  created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE transaction_log (
  log_id              BIGSERIAL PRIMARY KEY,
  recorded_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
  trade_id            TEXT,
  scenario            TEXT,           -- happy-path, insufficient-cash, F1-F6
  step                TEXT NOT NULL, -- SETUP, PROPOSE, APPROVE, REJECT,
```

## Original PDF — page 25

```text
  WITHDRAW
    acting_party        TEXT NOT NULL,
    outcome             TEXT NOT NULL, -- COMMITTED or REJECTED (rejected
  commands are logged too)
    error_code          TEXT,
    update_id           TEXT,
    ledger_offset       BIGINT,
    created_templates TEXT[],
    archived_templates TEXT[],
    stakeholders        TEXT[],         -- who saw it, i.e. recipients
    notional            NUMERIC(28,10), -- value moved in this step (0 for non-
  settlement steps)
    payload_bytes       INTEGER,        -- size of the JSON transaction returned
  (proxy)
    est_traffic_bytes INTEGER,
    est_fee_usd         NUMERIC(18,6),
    est_cc_burned       NUMERIC(18,6),
    est_cc_rewarded     NUMERIC(18,6),
    cc_price_usd        NUMERIC(18,6), -- assumption, dated
    reward_ratio        NUMERIC(6,4), -- 0 unless modelling a featured app
    calibrated          BOOLEAN NOT NULL DEFAULT false
  );


6.4 Output files (deliverables)
 File                    Contents                                 Used for
  samples/settlements.   One completed settlement and F1–F6,      "Completed and rejected
 json                    with status timelines                    settlement examples"
  samples/transaction_   Every ledger transaction from the demo   Research exhibit, fee analysis
 log.csv                 runs
  docs/SETUP.md          Install and run guide                    "Setup guide" deliverable

7. Roles and timeline
Role split (from the master doc)
The names and roles come from the master doc. What each backend role owns is a suggestion to
confirm.
```

## Original PDF — page 26

```text
 Role        Who       Owns                                                  Week 2 target (8–14
                                                                             Dec)
 Backend     Kezmo Daml templates, Daml Script tests for the happy path      Happy path passing in
 1           nd    and F1–F6, setup script                                   dpm test

 Backend     Tanma FastAPI app, ledger client, auth (token to party),        Propose and approve
 2           y     idempotency                                               working from curl
 Frontend    Taehu     Dashboard: holdings, trade details, approve/reject,   Screens working on
             n         status, audit trail, fee meter panel                  sample JSON
 Data/Inte   Wei       PostgreSQL schema, audit and transaction logger, fee Schema migrated; fee
 gration     Feng      model with rewards, CSV export, LocalNet calibration, model with unit tests
                       hand-off to Dex
 Research Dex          Thesis, source ledger, demand and token-value         Tells Data/Integration
                       findings, counter-thesis                              which columns the exhibit
                                                                             needs

MVP cut line (must have by 21 Dec): happy path on the sandbox; F1, F2, F4 and F5; the
dashboard; PostgreSQL audit trail and transaction log CSV; an uncalibrated fee meter including
rewards. F3, F6 and LocalNet calibration follow in 22–28 Dec.
Extensions if time allows: proposal expiry, a third-bank privacy demo, a batch simulator for
research data, one Ledger API user per bank, Canton token-standard (CIP-56) interfaces.

8. Decisions
 1. Issuers: two (BondIssuer and CashIssuer, recommended) or one combined issuer?
 2. Local environment: dpm sandbox for development, and LocalNet only for fee calibration?
    Who has a machine with 16 GB RAM or more?
 3. Backend auth: simple demo bearer tokens per bank (recommended for the MVP) or JWT?
 4. Python types: hand-written Pydantic models for the 4 templates (recommended). Who keeps
    them in sync when Backend 1 changes a template?
 5. Backend split: Kezmond on Daml and Tanmay on FastAPI, as suggested in section 7?
 6. Research hand-off: which columns and runs does Dex need for the demand and token-value
    exhibit, and by when?
 7. Ways of working: branch per feature, PR review by one other member, GitHub Issues for the
    task board.
```

## Original PDF — page 27

```text
Sources
  Team master document "Canton" (Google Doc, read 9 Dec 2026):
  https://docs.google.com/document/d/1u_7poJzOQxBfMvdMV8KhE-C6dhiHC2Euv1Q9E-
  XDaDA/edit
  Team chat export (Canton Grp 1, 30 Nov to 7 Dec 2026) and "Member allocation and timeline"
  document
  Canton Network docs, CN Quickstart and LocalNet:
  https://docs.canton.network/appdev/quickstart
  Canton Network docs, installation troubleshooting and resource limits:
  https://docs.canton.network/appdev/troubleshooting-guide/installation-issues
  Canton Network docs, dpm: https://docs.canton.network/sdks-tools/cli-tools/dpm
  Digital Asset docs, dpm sandbox: https://docs.digitalasset.com/build/3.4/component-
  howtos/application-development/dpm-sandbox.html
  Digital Asset docs, JSON Ledger API references:
  https://docs.digitalasset.com/build/3.5/reference/json-api/json-api.html
  Digital Asset docs, JS/TS codegen: https://docs.digitalasset.com/build/3.5/component-
  howtos/application-development/daml-codegen-javascript.html
  Synchronizer traffic and fees: https://docs.canton.network/global-
  synchronizer/deployment/synchronizer-traffic.md
  Tokenomics of the Global Synchronizer:
  https://docs.canton.network/overview/reference/tokenomics-of-gs
  Canton Network docs, app rewards (CIP-0078, CIP-0104):
  https://docs.canton.network/appdev/app-rewards
  Canton Network blog, transaction-based revenue for apps (62% reward allocation):
  https://www.canton.network/blog/earn-with-every-transaction-continuous-transaction-based-
  revenue-for-apps-and-assets-on-canton
  Noves CC data, app rewards recovery (12 Nov 2026): https://ccdata.noves.fi/earnings
  CoinGabbar, CIP-0129 universal burn: https://www.coingabbar.com/en/canton-coin-tokenomics-
  burn-mint-equilibrium-cip-0129
```
