import { useEffect, useState } from "react";

export function navigate(path: string) {
  if (path !== location.pathname + location.search) history.pushState({}, "", path);
  window.dispatchEvent(new Event("app:navigate"));
}

export function usePath(): string {
  return useLocation(() => location.pathname);
}

/** One query parameter of the current URL, or null. Follows back and forward like usePath. */
export function useQueryParam(name: string): string | null {
  return useLocation(() => new URLSearchParams(location.search).get(name));
}

function useLocation<T extends string | null>(read: () => T): T {
  const [value, setValue] = useState(read);
  useEffect(() => {
    const on = () => setValue(read());
    window.addEventListener("popstate", on);
    window.addEventListener("app:navigate", on);
    return () => { window.removeEventListener("popstate", on); window.removeEventListener("app:navigate", on); };
  }, []);
  return value;
}

export function Link(props: { to: string; className?: string; children: React.ReactNode; "aria-current"?: "page" }) {
  return (
    <a href={props.to} className={props.className} aria-current={props["aria-current"]}
       onClick={(e) => { if (e.metaKey || e.ctrlKey) return; e.preventDefault(); navigate(props.to); }}>
      {props.children}
    </a>
  );
}
