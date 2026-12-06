import { useEffect, useRef, useState } from "react";

/**
 * Unitool wordmark: the real "uni" from the Uniware logo (blue gradient + leaf), followed by TOOL drawn on the same
 * grid in Uniware green, with the two O's as eyes. The pupils follow the pointer when `alive` is set.
 */
export function UnitoolLogo({ height = 32, alive = true }: { height?: number; alive?: boolean }) {
  const ref = useRef<SVGSVGElement | null>(null);
  const [look, setLook] = useState({ x: 2.2, y: -1.4 });
  const id = useRef(`ut${Math.random().toString(36).slice(2, 7)}`).current;

  useEffect(() => {
    if (!alive) return;
    const move = (e: PointerEvent) => {
      const box = ref.current?.getBoundingClientRect();
      if (!box) return;
      // Eye centres sit at roughly 64% and 80% of the width, 55% of the height.
      const cx = box.left + box.width * 0.72, cy = box.top + box.height * 0.55;
      const dx = e.clientX - cx, dy = e.clientY - cy;
      const d = Math.hypot(dx, dy) || 1;
      const r = Math.min(4.2, d / 40);
      setLook({ x: (dx / d) * r, y: (dy / d) * r });
    };
    window.addEventListener("pointermove", move);
    return () => window.removeEventListener("pointermove", move);
  }, [alive]);

  const g = (s: string) => `${id}-${s}`;
  const green = "#adc90e";
  const eye = (cx: number) => (
    <g>
      <circle cx={cx} cy={42.45} r={16.9} fill="#ffffff" stroke={green} strokeWidth={9.2} />
      <circle cx={cx + look.x} cy={42.45 + look.y} r={6.4} fill="#0b4f5c" />
      <circle cx={cx + look.x + 2.2} cy={42.45 + look.y - 2.3} r={1.9} fill="#ffffff" />
    </g>
  );

  return (
    <svg ref={ref} role="img" aria-label="Unitool" height={height} viewBox="6 6 300 66" style={{ display: "block" }}>
      <defs>
        <clipPath id={g("leaf")}><path d="M114.63,33.55a15.6,15.6,0,0,1-1.56-8.72c.31-4.68,4.68-8.42,10.28-8.73,4.06-.62,5.61-2.18,8.11-4.67-.32,8.72-.63,13.4-9.66,15.26C117.75,27.94,115.56,29.81,114.63,33.55Z" /></clipPath>
        <linearGradient id={g("lg1")} x1="743.19" y1="484.13" x2="743.19" y2="511.89" gradientTransform="translate(-621.01 -514.91) scale(1 1.08)" gradientUnits="userSpaceOnUse">
          <stop offset="0" stopColor="#b7c905" /><stop offset="0.74" stopColor="#83b627" />
        </linearGradient>
        <clipPath id={g("u2")}><path d="M97.65,51.31H94.37C92.82,32.93,81.13,21.4,55,21.32v.08h0v-.08H43.89v30H39.17c-10.55.31-15.22-8.1-15.53-17.12V21.32H14.76v8.34c.31,12.77,2.8,20.25,5.61,23.68,5,7.16,17,12.15,37.86,13.09h0V36.67h5.61c8.87,0,14.64,7.93,14.64,16.81v13c22.75-1.25,33.5-6.86,38.17-13.09,4.37-5.92,5.93-11.22,5.93-23.68v-2h-.32c-3.27,1.25-6.27,3.11-7.63,8.1.31,10-7.64,15.27-17,15.58" /></clipPath>
        <linearGradient id={g("lg2")} x1="69.13" y1="18.28" x2="69.13" y2="70.01" gradientUnits="userSpaceOnUse">
          <stop offset="0" stopColor="#249dd9" /><stop offset="0.29" stopColor="#249dd9" /><stop offset="0.82" stopColor="#00859a" /><stop offset="0.99" stopColor="#00859a" />
        </linearGradient>
        <clipPath id={g("u3")}><path d="M15.07,21.55v8.11c.31,12.77,2.8,20.25,5.61,23.68,5,7.16,17,11.53,37.55,13.09h0l-14.34-.16H43C17.41,66,9,52.87,7.43,33.86l-.1-12.54h7.74" /></clipPath>
        <linearGradient id={g("lg3")} x1="69.6" y1="16.72" x2="69.6" y2="73.75" gradientUnits="userSpaceOnUse">
          <stop offset="0" stopColor="#3db0dd" /><stop offset="0.47" stopColor="#3db0dd" /><stop offset="0.81" stopColor="#0a92a9" /><stop offset="0.99" stopColor="#0a92a9" />
        </linearGradient>
        <clipPath id={g("u4")}><path d="M78.48,66.43c22.44-1.87,33.19-6.86,37.86-13.09,4.37-5.92,5.92-11.22,5.92-23.68v-2h0c4-.94,6.24-1.56,8.57-5.61v.31l-.31,15.58h0c-2.09,15.73-11.22,26.18-34.28,28.43l-17.6.09" /></clipPath>
      </defs>
      {/* "uni" from the Uniware logo */}
      <g clipPath={`url(#${g("leaf")})`}><rect x="113.53" y="6.16" width="17.32" height="29.87" transform="translate(193.67 122.42) rotate(-135)" fill={`url(#${g("lg1")})`} /></g>
      <path d="M122.5,21.15c-1.47.54-4.72,1.9-6.25,4.18-.91,1.43-1.25,2.88-1.62,5.49-.18-3.79.48-6.1,1.69-7.52,1.79-1.7,2.39-2,5.92-3.32,4.12-1.33,6.49-2.71,8.36-6.44C128.69,18.72,126.33,19.81,122.5,21.15Z" fill="#fff" />
      <g clipPath={`url(#${g("u2")})`}><rect x="10.55" y="18.28" width="117.17" height="51.73" stroke="#9cd8f7" strokeMiterlimit="10" strokeWidth="0.31" fill={`url(#${g("lg2")})`} /></g>
      <g clipPath={`url(#${g("u3")})`}><rect x="0.58" y="16.72" width="138.05" height="57.03" fill={`url(#${g("lg3")})`} /></g>
      <g clipPath={`url(#${g("u4")})`}><rect x="0.73" y="17.03" width="138.05" height="57.03" fill={`url(#${g("lg3")})`} /></g>
      {/* TOOL, on the logo's grid: 11.25-wide rounded strokes, x-height 20.9 to 64 */}
      <rect x="135.5" y="20.9" width="36" height="11.25" rx="5.62" fill={green} />
      <rect x="147.88" y="20.9" width="11.25" height="43.1" rx="5.62" fill={green} />
      {eye(197.6)}
      {eye(244.4)}
      <rect x="270" y="20.9" width="11.25" height="43.1" rx="5.62" fill={green} />
      <rect x="270" y="52.75" width="32" height="11.25" rx="5.62" fill={green} />
    </svg>
  );
}
