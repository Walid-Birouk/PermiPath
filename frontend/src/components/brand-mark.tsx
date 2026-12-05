import { useId } from "react";

type BrandMarkProps = {
  className?: string;
  size?: number;
};

export function BrandMark({ className, size = 28 }: BrandMarkProps) {
  const maskId = useId();

  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 100 100"
      fill="none"
      xmlns="http://www.w3.org/2000/svg"
      aria-hidden="true"
      className={className}
    >
      <defs>
        <mask id={maskId}>
          <rect width="100" height="100" fill="white" />
          <circle cx="64.85" cy="27.15" r="8.2" fill="black" />
        </mask>
      </defs>
      <rect width="100" height="100" rx="22" fill="#2563EB" />
      <path
        d="M 29 83.6 L 29 42 A 21 21 0 1 1 50 63 L 44 63"
        stroke="white"
        strokeWidth="9.2"
        strokeLinecap="butt"
        strokeLinejoin="round"
        mask={`url(#${maskId})`}
      />
      <circle cx="64.85" cy="27.15" r="4.5" fill="white" />
    </svg>
  );
}
