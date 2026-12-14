// Daml Decimal amounts are strings with up to ten decimal places.
// BigInt keeps mock balance changes exact; Number/parseFloat are never used.
const SCALE = 10n ** 10n

function units(value: string): bigint {
  if (!/^\d{1,18}(?:\.\d{1,10})?$/.test(value)) {
    throw new Error(`Invalid non-negative decimal amount: ${value}`)
  }
  const [whole, fraction = ''] = value.split('.')
  return BigInt(whole) * SCALE + BigInt(fraction.padEnd(10, '0'))
}

function amount(value: bigint): string {
  if (value < 0n) throw new Error('A holding cannot have a negative balance.')
  const whole = (value / SCALE).toString()
  const fraction = (value % SCALE).toString().padStart(10, '0').replace(/0+$/, '')
  return fraction ? `${whole}.${fraction}` : whole
}

export const addAmounts = (a: string, b: string): string => amount(units(a) + units(b))
export const subtractAmounts = (a: string, b: string): string => amount(units(a) - units(b))
export const hasEnough = (available: string, required: string): boolean => units(available) >= units(required)

export function formatAmount(value: string): string {
  const [whole, fraction] = amount(units(value)).split('.')
  const grouped = whole.replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  return fraction ? `${grouped}.${fraction}` : grouped
}
