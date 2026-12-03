const s = { fill: "none", stroke: "currentColor", strokeWidth: 1.8, strokeLinecap: "round", strokeLinejoin: "round" } as const;

export const HomeIcon = () => (
  <svg viewBox="0 0 24 24" {...s}><path d="M3 10.5 12 3l9 7.5" /><path d="M5 9.5V20h14V9.5" /><path d="M10 20v-5h4v5" /></svg>
);
export const MicIcon = () => (
  <svg viewBox="0 0 24 24" {...s}><rect x="9" y="3" width="6" height="11" rx="3" /><path d="M5.5 11a6.5 6.5 0 0 0 13 0" /><path d="M12 17.5V21" /></svg>
);
export const StopIcon = () => (
  <svg viewBox="0 0 24 24" fill="currentColor"><rect x="7" y="7" width="10" height="10" rx="2.5" /></svg>
);
export const CheckIcon = () => (
  <svg viewBox="0 0 24 24" {...s}><path d="m5 12.5 4.5 4.5L19 7.5" /></svg>
);
export const ReviewIcon = () => (
  <svg viewBox="0 0 24 24" {...s}><rect x="4" y="3.5" width="16" height="17" rx="3" /><path d="m8 12 2.5 2.5L16 9" /></svg>
);
export const BookIcon = () => (
  <svg viewBox="0 0 24 24" {...s}><path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v15H6.5A2.5 2.5 0 0 0 4 20.5z" /><path d="M4 20.5A2.5 2.5 0 0 0 6.5 23H20v-5" /></svg>
);
export const PeopleIcon = () => (
  <svg viewBox="0 0 24 24" {...s}><circle cx="9" cy="8" r="3.5" /><path d="M2.5 20a6.5 6.5 0 0 1 13 0" /><path d="M16 4.6a3.5 3.5 0 0 1 0 6.8" /><path d="M18 14.2a6.5 6.5 0 0 1 3.5 5.8" /></svg>
);
export const CameraIcon = () => (
  <svg viewBox="0 0 24 24" {...s}><path d="M4 8.5A2.5 2.5 0 0 1 6.5 6h1.6l1.2-2h5.4l1.2 2h1.6A2.5 2.5 0 0 1 20 8.5v9a2.5 2.5 0 0 1-2.5 2.5h-11A2.5 2.5 0 0 1 4 17.5z" /><circle cx="12" cy="13" r="3.5" /></svg>
);
export const GearIcon = () => (
  <svg viewBox="0 0 24 24" {...s}><circle cx="12" cy="12" r="3" /><path d="M12 2.5v3M12 18.5v3M4.2 6.5l2.6 1.5M17.2 16l2.6 1.5M4.2 17.5l2.6-1.5M17.2 8l2.6-1.5" /></svg>
);
export const BugIcon = () => (
  <svg viewBox="0 0 24 24" {...s}><path d="M12 3 2.5 20h19z" /><path d="M12 10v4.5" /><path d="M12 17.2v.3" /></svg>
);
