"use client";
/** Simple SVG avatar. The mouth animates only while speaking (and only if the user allows motion). No external assets. */
export function Avatar({ speaking }: { speaking: boolean }) {
  return (
    <svg viewBox="0 0 100 100" width="72" height="72" role="img" aria-label={speaking ? "Assistant avatar, speaking" : "Assistant avatar"}>
      <circle cx="50" cy="50" r="46" fill="rgb(var(--brand))" opacity="0.18" />
      <circle cx="50" cy="50" r="40" fill="rgb(var(--surface))" stroke="rgb(var(--brand))" strokeWidth="3" />
      <circle cx="36" cy="42" r="4.5" fill="rgb(var(--ink))" />
      <circle cx="64" cy="42" r="4.5" fill="rgb(var(--ink))" />
      <g transform="translate(50 65)">
        <ellipse className={speaking ? "talking" : ""} rx="12" ry="5" fill="rgb(var(--brand))" />
      </g>
    </svg>
  );
}
