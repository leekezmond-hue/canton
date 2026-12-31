type IconName = 'overview' | 'trade' | 'activity' | 'fees' | 'shield' | 'holdings' | 'pending' | 'history' | 'search' | 'plus' | 'refresh' | 'arrow' | 'bank'

export function Mark() {
  return <svg className="brand-symbol" viewBox="0 0 40 40" fill="none" aria-hidden="true">
    <path d="m34 12-14-8L6 12v16l14 8 14-8" stroke="#82e5c5" strokeWidth="4" strokeLinejoin="round" />
    <path d="m27 16-7-4-7 4v8l7 4 7-4" stroke="white" strokeWidth="3.5" strokeLinejoin="round" />
  </svg>
}

export function Icon({ name }: { name: IconName }) {
  return (
    <svg className="icon" viewBox="0 0 20 20" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      {name === 'holdings' && <path d="M4 4h11v3M4 4a2 2 0 0 0 0 4h13v9H4a2 2 0 0 1-2-2V6m15 5h-4v3h4" />}
      {name === 'pending' && <><circle cx="10" cy="10" r="7.5" /><path d="M10 5.5V10l3 2" /></>}
      {name === 'history' && <path d="M2.5 3v5H7M3 8a7.3 7.3 0 1 1 .9 6M10 6v4l3 1.5" />}
      {name === 'search' && <><circle cx="8.5" cy="8.5" r="5.75" /><path d="m13 13 4.5 4.5" /></>}
      {name === 'plus' && <path d="M3 10h14M10 3v14" />}
      {name === 'refresh' && <path d="M17 3v5h-5M3 17v-5h5M3.5 7.5A7 7 0 0 1 16.7 8M16.5 12.5A7 7 0 0 1 3.3 12" />}
      {name === 'arrow' && <path d="M3 10h14m-6-6 6 6-6 6" />}
      {name === 'bank' && <path d="m2 7 8-5 8 5H2Zm3 3v5m5-5v5m5-5v5M2 18h16" />}
      {name === 'overview' && <path d="M3 3h5v5H3zM12 3h5v5h-5zM3 12h5v5H3zM12 12h5v5h-5z" />}
      {name === 'trade' && <path d="M3 6h13m-4-4 4 4-4 4M17 14H4m4-4-4 4 4 4" />}
      {name === 'activity' && <path d="M4 3h12v14H4zM7 7h6M7 10h6M7 13h4" />}
      {name === 'fees' && <path d="M15 5H7a3 3 0 0 0 0 6h6a3 3 0 0 1 0 6H5M10 2v16" />}
      {name === 'shield' && <path d="m10 2 7 3v5c0 4-7 8-7 8s-7-4-7-8V5zM6 10l3 3 5-6" />}
    </svg>
  )
}
