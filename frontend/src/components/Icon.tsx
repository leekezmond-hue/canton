type IconName = 'overview' | 'trade' | 'activity' | 'fees' | 'shield'

export function Icon({ name }: { name: IconName }) {
  return (
    <svg viewBox="0 0 20 20" aria-hidden="true">
      {name === 'overview' && <path d="M3 3h5v5H3zM12 3h5v5h-5zM3 12h5v5H3zM12 12h5v5h-5z" />}
      {name === 'trade' && <path d="M3 6h13m-4-4 4 4-4 4M17 14H4m4-4-4 4 4 4" />}
      {name === 'activity' && <path d="M4 3h12v14H4zM7 7h6M7 10h6M7 13h4" />}
      {name === 'fees' && <path d="M15 5H7a3 3 0 0 0 0 6h6a3 3 0 0 1 0 6H5M10 2v16" />}
      {name === 'shield' && <path d="m10 2 7 3v5c0 4-7 8-7 8s-7-4-7-8V5zM6 10l3 3 5-6" />}
    </svg>
  )
}
