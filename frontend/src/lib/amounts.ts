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
export const equalAmounts = (a: string, b: string): boolean => units(a) === units(b)

// Each holding must fit Daml Decimal; a portfolio sum may exceed that size.
export const sumAmounts = (values: readonly string[]): string => amount(values.reduce((total, value) => total + units(value), 0n))

export function isPositiveAmount(value: string): boolean {
  try { return units(value.trim()) > 0n } catch { return false }
}

export const normalizeAmount = (value: string): string => amount(units(value.trim()))

// Only the informational unit price is rounded. The trade's amounts stay exact.
export function pricePerUnit(total: string, quantity: string): { amount: string; approximate: boolean } {
  const divisor = units(quantity)
  if (divisor === 0n) throw new Error('Quantity must be positive.')
  const numerator = units(total) * SCALE
  return { amount: amount((numerator + divisor / 2n) / divisor), approximate: numerator % divisor !== 0n }
}

export function formatAmount(value: string): string {
  // Derived unit prices and portfolio sums can exceed a single holding's limit.
  if (!/^\d+(?:\.\d{1,10})?$/.test(value)) throw new Error(`Invalid display amount: ${value}`)
  const [whole, decimal = ''] = value.split('.')
  const fraction = decimal.replace(/0+$/, '')
  const grouped = BigInt(whole).toString().replace(/\B(?=(\d{3})+(?!\d))/g, ',')
  return fraction ? `${grouped}.${fraction}` : grouped
}
