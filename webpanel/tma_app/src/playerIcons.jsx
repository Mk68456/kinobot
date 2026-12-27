const paths={
 back:'M19 12H5m7-7-7 7 7 7',close:'M6 6l12 12M6 18 18 6',
 bookmark:'M6 4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v17l-6-4-6 4z',
 replay:'M10 2 6 5l4 3M7 5a8.6 8.6 0 1 1-3.1 5',
 down:'m6 9 6 6 6-6',right:'m9 6 6 6-6 6',check:'m5 12 4 4L19 6',
 headphones:'M3 15v-3a9 9 0 0 1 18 0v3M4 13h3a1 1 0 0 1 1 1v5a1 1 0 0 1-1 1H5a2 2 0 0 1-2-2v-3a2 2 0 0 1 1-2Zm16 0h-3a1 1 0 0 0-1 1v5a1 1 0 0 0 1 1h2a2 2 0 0 0 2-2v-3a2 2 0 0 0-1-2Z',
 hd:'M4 5h16q2 0 2 2v10q0 2-2 2H4q-2 0-2-2V7q0-2 2-2M6.5 9.5v5M10.5 9.5v5M7 12h3m4-2.5v5h1.4q2 0 2-2.5t-2-2.5z',
 expand:'M4 9V4h5m6 0h5v5M4 15v5h5m6 0h5v-5',shrink:'M9 4v5H4m11-5v5h5M4 15h5v5m6 0v-5h5',
 play:'M6 4.7Q6 2 8.4 3.4l12 7.3q2 1.3 0 2.6l-12 7.3Q6 22 6 19.3Z',
 pause:'M5 4h5v16H5zm9 0h5v16h-5z',next:'M4 5q0-2 2-.8l10.2 6.7q1.6 1.1 0 2.2L6 19.8Q4 21 4 19zm14-1h2.5v16H18z',
 sound:'M3 9h4l5-4v14l-5-4H3ZM16 8.5a5 5 0 0 1 0 7m3-10a9 9 0 0 1 0 13',
 mute:'M3 9h4l5-4v14l-5-4H3Zm13 1 5 5m0-5-5 5',
 settings:'M9.8 3.8 10.6 2h2.8l.8 1.8 2.1.9 1.9-.7 1.9 2-0.8 1.9.9 2.1 1.8.8v2.6l-1.8.8-.9 2.1.7 1.9-2 1.9-1.9-.8-2.1.9-.8 1.8h-2.6l-.8-1.8-2.1-.9-1.9.7-1.9-2 .8-1.9-.9-2.1L2 13.2v-2.6l1.8-.8.9-2.1L4 5.8l2-1.9 1.9.8zM15.5 12a3.5 3.5 0 1 1-7 0 3.5 3.5 0 1 1 7 0',
 bars:'M4 10v4m4-8v12m4-15v18m4-14v10m4-7v4'
}
export function Icon({ name }) {
  const solid = ['play', 'pause', 'next'].includes(name)
  return <svg viewBox="0 0 24 24" aria-hidden="true" fill={solid ? 'currentColor' : 'none'} stroke="currentColor"
    strokeWidth={solid ? 0 : name === 'replay' ? 1.5 : 1.85} strokeLinecap="round" strokeLinejoin="round">
    <path d={paths[name]} />
  </svg>
}

export function Control({ icon, label, children, className = '', ...props }) {
  return <button type="button" aria-label={label} className={'kt-icon ' + className} {...props}>
    <Icon name={icon} />{children}
  </button>
}
