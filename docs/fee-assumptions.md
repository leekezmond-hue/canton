# Fee model assumptions

Version: **2026-12-11** (draft, uncalibrated). Rows in `transaction_log` record this date in `assumptions_version`.

The sandbox charges no fees and has no Canton Coin (CC), so the demo cannot measure what a settlement would cost on the Canton Network. Instead, the backend estimates the Global Synchronizer traffic fee for every ledger command it submits and stores the estimate next to the command in `transaction_log`. This page lists every input to that estimate, where each figure comes from and when it was checked. Every figure below is either an assumption of ours or a value read from a dated source. None of them is a measurement until LocalNet calibration happens, and that is not in the timeline.

## How the network charges for traffic

Each validator's participant pays for the messages it sends through the Global Synchronizer's sequencer. Traffic is accounted per participant, so all parties hosted on one participant share one traffic balance. Each participant gets a free allowance (the base rate). Beyond it, the participant buys extra traffic by burning CC. The price is set in USD per MB and converted to CC at the exchange rate the super validators record on the current mining round. Confirmation responses from the other participants have been free since the first part of CIP-0104 went live, so this estimate counts only the submitting participant's message.

## The formula

For each ledger command:

```
traffic_bytes  = est_message_bytes x (1 + recipients x 0.0004)
billable_bytes = traffic_bytes                     (see "Free base rate" below)
fee_usd        = billable_bytes / 1,000,000 x traffic_price_usd_per_mb
cc_burned      = fee_usd / cc_price_usd
cc_rewarded    = cc_burned x reward_ratio
net_cc         = cc_burned - cc_rewarded
```

Each term maps to a `transaction_log` column of the same name with an `est_` prefix for the outputs. `est_net_cc` is computed by the database. The backend computes the rest in `backend/fee_model.py`, whose defaults match this page, and rounds `traffic_bytes` down to a whole byte (the 5, 20 and 50 KB cases need no rounding). Its tests check the worked example below, so a change to one has to be made in the other.

## Parameters

| Parameter | Value used | Kind | Source, checked 11 Dec 2026 |
| --- | --- | --- | --- |
| `traffic_price_usd_per_mb` | 60 USD per MB | Published configuration | Canton docs, synchronizer traffic page: `extraTrafficPrice` of 60.0 in the example configuration, the same on the DevNet, TestNet and MainNet tabs. The live value on Scan was not checked |
| 1 MB | 1,000,000 bytes | Published configuration | Implied by the same page's formulas, which divide by 1,000,000 |
| Delivery surcharge | 0.0004 per recipient | Published configuration | Same page: `readVsWriteScalingFactor` of 4, in basis points. Its example charges a 1 MB message to 10 recipients as 1,004,000 bytes |
| Free base rate | 400,000 bytes per 20 minutes, per participant | Published configuration | Same page: `burstAmount` of 400,000 and a `burstWindow` of 1,200,000,000 microseconds |
| `cc_price_usd` | 0.068514 USD | Market price | CoinGecko API, id `canton-network`, last updated 11 Dec 2026 02:11 UTC. Burns actually use the on-ledger `amuletPrice` that the super validators vote on, which can differ |
| `reward_ratio` | 0 | Our position | Only featured apps earn app rewards (CIP-0078), and this demo is not one |
| `reward_ratio` (featured case) | 0.75 | Illustrative | Noves CC data showed rewards recovering about 74.8% of each CC burned on 12 Nov 2026, as recorded in the team's build plan. Not rechecked on 11 Dec |
| `est_message_bytes` | 5,000 / **20,000** / 50,000 bytes (low / **base** / high) | Our assumption | Not measured. The size of a confirmation request depends on the contracts and views it carries, and the sandbox does not expose it. `payload_bytes` (the JSON the Ledger API returns) is logged as a rough proxy only |
| `recipients` | 2 to 4, by step (table below) | Our assumption | Assumes each party runs on its own participant, as it would in a real deployment. The mediator is not counted |

### Recipients per step

| Step | Parties that see it | `recipients` |
| --- | --- | --- |
| SETUP (issue one holding) | the issuer and the owner | 2 |
| PROPOSE | BankA, BankB (observer), BondIssuer | 3 |
| APPROVE | BankA, BankB, BondIssuer, CashIssuer | 4 |
| REJECT or WITHDRAW | BankA, BankB, BondIssuer | 3 |

The surcharge is small. Four recipients add 0.16% to a message, so the recipient count barely changes the result. `est_message_bytes` is the input that matters.

## Rules the backend follows

1. **One estimate per ledger command.** A settlement is two commands, PROPOSE and APPROVE, so it gets two rows.
2. **Free base rate.** `est_billable_bytes` equals `est_traffic_bytes`, which treats the free allowance as already used up. The estimate is therefore the marginal cost of one more settlement for a participant that is already busy. At demo volume the free allowance would cover everything: 400,000 bytes per 20 minutes is about 19 base-case submissions per participant, so a bank proposing or approving fewer trades than that would pay nothing.
3. **Rejected commands.** F2 (`E_INSUFFICIENT_FUNDS`) and F6 (`E_ASSET_LOCKED`) fail during Daml interpretation on the submitting participant. We assume this happens before anything is sent to the sequencer, so these rows get 0 traffic and 0 fee. They record `est_message_bytes` as 0 and keep the step's `recipients`, so the stored inputs reproduce the zero estimate. The traffic docs do not cover this case. They only say that events rejected after sequencing still use traffic and that not every failed submission does. This needs checking on LocalNet.
4. **Requests that never reach the ledger.** F4 (`E_UNAUTHORIZED`) and F5 (`E_DUPLICATE_REQUEST`) are stopped by the backend, so they produce an `audit_events` row but no `transaction_log` row and no fee.
5. **Every row records its inputs** (`assumptions_version`, `recipients`, `est_message_bytes`, `traffic_price_usd_per_mb`, `cc_price_usd`, `reward_ratio`, `calibrated`), so any estimate can be recomputed with other values later.

## Worked example

One completed settlement, PROPOSE (3 recipients) plus APPROVE (4 recipients), at 60 USD per MB and 0.068514 USD per CC:

| Case | Traffic | Fee | CC burned | Net CC, not featured | Net CC, featured (0.75) |
| --- | --- | --- | --- | --- | --- |
| Low (5,000 bytes) | 10,014 bytes | 0.60 USD | 8.77 | 8.77 | 2.19 |
| **Base (20,000 bytes)** | **40,056 bytes** | **2.40 USD** | **35.08** | **35.08** | **8.77** |
| High (50,000 bytes) | 100,140 bytes | 6.01 USD | 87.70 | 87.70 | 21.92 |

In the base case, the APPROVE row alone is 20,032 bytes, 1.20192 USD and 17.5427 CC. A rejected or withdrawn trade (PROPOSE plus REJECT or WITHDRAW) costs almost the same as a settled one: 40,048 bytes in the base case.

The team's build plan first gave 40,560 bytes, 2.43 USD and about 16 CC for the same settlement, and was updated to match this page on 11 Dec 2026. Two things changed. Its delivery surcharge was 0.4% per recipient instead of 0.04%, which overstated the bytes by about 1%. It used a CC price of 0.15 USD instead of 0.068514 USD, which more than doubles the CC burned for the same USD fee.

## What the numbers show, and their limits

- **The fee does not depend on the value settled.** It depends on message size and recipients, so a 500 USD trade and a 500 million USD trade cost the same. This is the main weak link between settlement value and token demand.
- **The free base rate absorbs low volume.** A participant sending fewer than about 19 base-case transactions per 20 minutes pays nothing, so occasional institutional use creates no burn at all.
- **Fees are fixed in USD.** When the CC price falls, more CC is burned for the same activity, and when it rises, less is. Burn measured in CC therefore moves with the price as well as with usage.
- **Featured apps get most of the burn back.** At a reward ratio of 0.75, three quarters of the CC burned returns as newly minted rewards, so the net demand is a quarter of the burn. CIP-0104 (approved 27 Oct 2026, not yet active) will replace activity-based app rewards with traffic-based ones, which may change this ratio.
- **The message size is a guess.** It decides the result and has not been measured. Until LocalNet calibration, every figure here is an estimate with `calibrated = false`.
- **Traffic is bought in top-ups, not per message.** The minimum top-up is 200,000 bytes (12 USD, about 175 CC at the price above), so a real participant pays in chunks. The per-command figure is an average cost.
- **Prices are from one day.** The traffic price and the CC price should be checked again, on Scan and at the market, before any figure is quoted in the research note.

## Calibration (not scheduled)

LocalNet runs the Global Synchronizer on one machine with metered traffic. To calibrate, read the submitting validator's traffic balance before and after each PROPOSE and APPROVE, replace `est_message_bytes` with the measured figure, write new rows with `calibrated = true`, and check whether F2 and F6 use any traffic. It needs about 16 GB of RAM, and nobody is assigned to it yet (open decision 2 in `AGENTS.md`).

## Sources

All checked on 11 Dec 2026.

- Canton Network docs, synchronizer traffic: https://docs.canton.network/global-synchronizer/deployment/synchronizer-traffic.md
- Canton Network docs, tokenomics of the Global Synchronizer: https://docs.canton.network/overview/reference/tokenomics-of-gs
- Canton Network docs, app rewards (CIP-0078, CIP-0104): https://docs.canton.network/appdev/app-rewards
- CoinGecko API, Canton Coin price: https://api.coingecko.com/api/v3/simple/price?ids=canton-network&vs_currencies=usd&include_last_updated_at=true
- Noves CC data, app rewards recovery (12 Nov 2026, via the team's build plan, not rechecked): https://ccdata.noves.fi/earnings
