/**
 * 暫代的教練頭像（ROY-781）：小圓形、底色 #0f766e，裡面兩條白色膠囊眼睛。
 * 外型照 gc-coach 的 coach-avatar-B-v3 簡化；會動的版本是另一張票，這裡不做動畫。
 */
export function CoachAvatar({ size = 48, className = '' }: { size?: number; className?: string }) {
  return (
    <svg data-testid="coach-avatar" viewBox="0 0 200 200" width={size} height={size} aria-hidden className={`shrink-0 ${className}`}>
      <circle cx="100" cy="100" r="96" fill="#0f766e" />
      <rect x="70" y="82" width="20" height="46" rx="10" fill="#fff" />
      <rect x="110" y="82" width="20" height="46" rx="10" fill="#fff" />
    </svg>
  )
}
