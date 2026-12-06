type P = { size?: number; color?: string };
const base = (size = 16, color = "currentColor") => ({
  width: size, height: size, viewBox: "0 0 24 24", fill: "none", stroke: color, strokeWidth: 1.75,
  strokeLinecap: "round" as const, strokeLinejoin: "round" as const, "aria-hidden": true,
});
export const Plus = (p: P) => <svg {...base(p.size, p.color)}><path d="M12 5v14M5 12h14" /></svg>;
export const Check = (p: P) => <svg {...base(p.size, p.color)}><path d="M20 6 9 17l-5-5" /></svg>;
export const Chevron = (p: P & { open?: boolean }) => <svg {...base(p.size, p.color)} style={{ transform: p.open ? "rotate(180deg)" : undefined }}><path d="m6 9 6 6 6-6" /></svg>;
export const FileText = (p: P) => <svg {...base(p.size, p.color)}><path d="M14 3H7a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V8z" /><path d="M14 3v5h5M9 13h6M9 17h6" /></svg>;
export const Download = (p: P) => <svg {...base(p.size, p.color)}><path d="M12 4v12M6 11l6 6 6-6M4 20h16" /></svg>;
export const Send = (p: P) => <svg {...base(p.size, p.color)}><path d="m22 2-7 20-4-9-9-4z" /><path d="M22 2 11 13" /></svg>;
export const Shield = (p: P) => <svg {...base(p.size, p.color)}><path d="M12 3 4 6v6c0 5 3.5 8 8 9 4.5-1 8-4 8-9V6z" /></svg>;
export const Pencil = (p: P) => <svg {...base(p.size, p.color)}><path d="M4 20h4L19 9l-4-4L4 16z" /></svg>;
export const External = (p: P) => <svg {...base(p.size, p.color)}><path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" /></svg>;
export const Lock = (p: P) => <svg {...base(p.size, p.color)}><rect x="5" y="11" width="14" height="10" rx="2" /><path d="M8 11V7a4 4 0 0 1 8 0v4" /></svg>;
export const Alert = (p: P) => <svg {...base(p.size, p.color)}><circle cx="12" cy="12" r="9" /><path d="M12 7v6M12 16.5v.5" /></svg>;
export const Spinner = (p: P) => <svg {...base(p.size, p.color)} className="spin"><path d="M12 3a9 9 0 1 0 9 9" /></svg>;
export const Trash = (p: P) => <svg {...base(p.size, p.color)}><path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3" /></svg>;
export const Info = (p: P) => <svg {...base(p.size, p.color)}><circle cx="12" cy="12" r="9" /><path d="M12 11v6M12 7.5v.5" /></svg>;
