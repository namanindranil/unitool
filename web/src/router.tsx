import { useEffect, useState } from "react";

export function navigate(path: string) {
  if (path !== location.pathname) history.pushState({}, "", path);
  window.dispatchEvent(new Event("app:navigate"));
}

export function usePath(): string {
  const [path, setPath] = useState(location.pathname);
  useEffect(() => {
    const on = () => setPath(location.pathname);
    window.addEventListener("popstate", on);
    window.addEventListener("app:navigate", on);
    return () => { window.removeEventListener("popstate", on); window.removeEventListener("app:navigate", on); };
  }, []);
  return path;
}

export function Link(props: { to: string; className?: string; children: React.ReactNode; "aria-current"?: "page" }) {
  return (
    <a href={props.to} className={props.className} aria-current={props["aria-current"]}
       onClick={(e) => { if (e.metaKey || e.ctrlKey) return; e.preventDefault(); navigate(props.to); }}>
      {props.children}
    </a>
  );
}
