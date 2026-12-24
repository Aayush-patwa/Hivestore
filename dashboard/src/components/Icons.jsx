const base = { width: 16, height: 16, viewBox: '0 0 24 24', fill: 'none', stroke: 'currentColor', strokeWidth: 2, strokeLinecap: 'round', strokeLinejoin: 'round' }
const make = (path) =>
  function Icon(props) {
    return (
      <svg {...base} {...props} aria-hidden="true">
        {path}
      </svg>
    )
  }

export const Download = make(<path d="M12 3v12m0 0 4-4m-4 4-4-4M5 21h14" />)
export const Cloud = make(<path d="M7 18a4 4 0 0 1-.6-7.96A6 6 0 0 1 18 9.5 4.25 4.25 0 0 1 17.5 18z" />)
export const Trash = make(<path d="M4 7h16M10 11v6m4-6v6M6 7l1 13h10l1-13M9 7V4h6v3" />)
export const Bolt = make(<path d="M13 2 4 14h7l-1 8 9-12h-7z" />)
export const Heart = make(<path d="M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.6-7 10-7 10z" />)
export const Skull = make(<path d="M12 3a8 8 0 0 0-5 14v3h10v-3a8 8 0 0 0-5-14zM9.5 12h.01M14.5 12h.01" />)
export const Scissors = make(<path d="M6 6a3 3 0 1 0 0 .01M6 18a3 3 0 1 0 0 .01M8.1 7.9 20 20M8.1 16.1 20 4" />)
export const Plus = make(<path d="M12 5v14M5 12h14" />)
export const Scan = make(<path d="M4 8V5a1 1 0 0 1 1-1h3M16 4h3a1 1 0 0 1 1 1v3M20 16v3a1 1 0 0 1-1 1h-3M8 20H5a1 1 0 0 1-1-1v-3M4 12h16" />)
export const Upload = make(<path d="M12 16V4m0 0-4 4m4-4 4 4M5 20h14" />)
export const Logout = make(<path d="M9 21H5a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h4M16 17l5-5-5-5M21 12H9" />)
