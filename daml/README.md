# Daml contracts

This directory contains the Canton settlement contracts and Daml Script tests.
The package is built with Daml SDK 3.8.0 through `dpm`.

```bash
cd daml
dpm build
dpm test
```

The development ledger is the in-memory Canton sandbox. It uses simulated
assets only and is wiped when the sandbox restarts.

## Contract model

The application has three ledger templates in
[`CantonSettlement.daml`](daml/CantonSettlement.daml):

| Template | Purpose | Signatory | Observers | Main choices |
| --- | --- | --- | --- | --- |
| `BondHolding` | A holding of simulated bonds | `issuer` | `owner`, plus `observers` | `ProposeTrade`, `Unlock`, `SettleBondTransfer` |
| `CashHolding` | A holding of simulated cash | `issuer` | `owner` | `SettleCashTransfer` |
| `TradeProposal` | A proposed bond-for-cash exchange | `seller` | `buyer` | `Accept`, `Reject`, `Withdraw` |

In Daml, a signatory authorizes creation of a contract. An observer can see a
contract but does not authorize its creation or control its choices. A choice's
controller is the party allowed to exercise that choice.

The current implementation uses the standard issuer-signatory asset pattern:
the issuer authorizes creation, while the owner is an observer and the
controller of owner choices. This lets a buyer receive a replacement holding
without having to co-sign the asset creation.

## `BondHolding`

Fields:

```text
issuer      : Party
owner       : Party
instrument  : Text
quantity    : Decimal
lockedFor   : Optional Text
observers   : [Party]
```

The template requires a positive quantity. For this demo, `ProposeTrade` also
requires the instrument to be `MOCK-BOND`.

### `ProposeTrade`

Controller: `owner`.

Arguments:

```text
buyer          : Party
cashIssuer     : Party
cashInstrument : Text
cashAmount     : Decimal
tradeId        : Text
```

The choice consumes the original bond contract and creates:

1. a replacement `BondHolding` with `lockedFor = Some tradeId`; and
2. a `TradeProposal` observed by the buyer.

The original contract is therefore not available for a second proposal. The
choice fails with `E_ASSET_LOCKED` if the bond is already locked.

### `Unlock`

Controller: `owner`.

The choice accepts the matching `tradeId`, consumes the locked holding, and
creates an unlocked replacement. `TradeProposal.Reject` and
`TradeProposal.Withdraw` use this choice.

### `SettleBondTransfer`

Controller: the current bond owner.

The choice accepts the matching `tradeId` and a `newOwner`. It consumes the
locked holding and creates one unlocked holding for the buyer.

## `CashHolding`

Fields:

```text
issuer     : Party
owner      : Party
instrument : Text
quantity   : Decimal
```

The quantity must be positive. `SettleCashTransfer` checks that the instrument
is `MOCK-CASH` and that the requested amount is no greater than the available
quantity.

The choice consumes the source cash holding and returns:

```text
(paidCash : ContractId CashHolding,
 change   : Optional (ContractId CashHolding))
```

If the source has more cash than the price, the remainder is returned to the
original owner as a new holding. If it has exactly the required amount, the
remainder is `None`.

## `TradeProposal`

Fields:

```text
tradeId        : Text
seller         : Party
buyer          : Party
bondHolding    : ContractId BondHolding
bondInstrument : Text
bondQuantity   : Decimal
cashIssuer     : Party
cashInstrument : Text
cashAmount     : Decimal
```

The seller signs the proposal. The buyer is an observer and controls the
decision choices.

### `Accept`

Controller: `buyer`.

Argument:

```text
cashHolding : ContractId CashHolding
```

The choice first fetches and validates the buyer's cash holding, then exercises
both asset-transfer choices in one Daml transaction:

1. cash moves to the seller;
2. bonds move to the buyer.

If the cash check fails, for example because BankB has only 400 cash, the
whole transaction fails. The proposal, locked bond, and cash holding remain
unchanged. This is the delivery-versus-payment guarantee.

The result is:

```text
(newBond  : ContractId BondHolding,
 paidCash : ContractId CashHolding,
 change   : Optional (ContractId CashHolding))
```

### `Reject`

Controller: `buyer`.

The choice archives the proposal, unlocks the reserved bond, and returns the
new unlocked bond CID. No cash is transferred.

### `Withdraw`

Controller: `seller`.

The choice has the same asset effect as `Reject`, but is initiated by the
seller. It returns the new unlocked bond CID.

## Lifecycle

```text
BondHolding
    |
    | BankA exercises ProposeTrade
    v
Locked BondHolding + TradeProposal (PENDING_APPROVAL)
    |                         |
    | BankA Withdraws          | BankB Rejects
    v                         v
Unlocked BondHolding      Unlocked BondHolding

TradeProposal.Accept
    |
    | one atomic transaction
    v
New BondHolding for BankB + CashHolding for BankA
```

The repository's HTTP status values such as `SETTLED`, `REJECTED`, and
`WITHDRAWN` are backend workflow values. They are not fields on the Daml
templates. The backend derives them from the proposal and ledger results.

There is currently no `SettlementRecord` template in the implementation. It
appears in the original project sketch, but adding it would be a contract
change and must be coordinated with the backend's Pydantic models.

## Current tests

[`Main.daml`](daml/Main.daml) contains Daml Script tests for:

- distinct BankA and BankB parties;
- issuer-authorized issuance;
- proposal and bond locking;
- successful atomic settlement;
- insufficient cash with unchanged holdings;
- BankA attempting BankB's approval;
- buyer rejection;
- replaying a consumed proposal.

Run them with:

```bash
cd daml
dpm test
```

## Mapping to the backend

The backend will submit JSON Ledger API v2 commands on behalf of the relevant
party. Important mappings are:

| Backend concept | Daml operation |
| --- | --- |
| Create a proposal | Exercise `BondHolding.ProposeTrade` as the seller |
| Approve | Exercise `TradeProposal.Accept` as the buyer, supplying a cash holding CID |
| Reject | Exercise `TradeProposal.Reject` as the buyer |
| Withdraw | Exercise `TradeProposal.Withdraw` as the seller |
| Read holdings | Query active `BondHolding` and `CashHolding` contracts |

Contract IDs are opaque strings and must not be reconstructed by the frontend.
All amounts crossing the HTTP boundary should remain decimal strings; Daml's
`Decimal` values must not be converted to binary floating-point numbers.
