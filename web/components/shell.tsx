"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect } from "react";
import { track } from "@/lib/log";
import { useOrg } from "./org";
import { BookIcon, BugIcon, GearIcon, HomeIcon, MicIcon, PeopleIcon, ReviewIcon } from "./icons";

const NAV = [
  { href: "/", label: "হোম", sub: "Overview", icon: HomeIcon },
  { href: "/capture", label: "বলুন", sub: "Record", icon: MicIcon },
  { href: "/review", label: "যাচাই", sub: "Review", icon: ReviewIcon, badge: true },
  { href: "/books", label: "খাতা", sub: "Books", icon: BookIcon },
  { href: "/parties", label: "বাকি", sub: "Dues", icon: PeopleIcon },
  { href: "/issues", label: "সমস্যা", sub: "Issues", icon: BugIcon },
  { href: "/settings", label: "সেটিংস", sub: "Settings", icon: GearIcon },
];

export function Shell({ children }: { children: React.ReactNode }) {
  const path = usePathname();
  const { org, orgs, setOrg, pending, error } = useOrg();
  useEffect(() => { track("page.view", { path }); }, [path]);
  const active = (href: string) => (href === "/" ? path === "/" : path.startsWith(href));

  return (
    <div className="shell">
      <aside className="sidebar">
        <div className="brand">
          <div className="brand-mark" aria-hidden>হ</div>
          <div>
            <div className="brand-name">Hisab</div>
            <div className="brand-org">{org?.name ?? "…"}</div>
          </div>
        </div>
        <nav aria-label="Main">
          {NAV.map(({ href, label, sub, icon: Icon, badge }) => (
            <Link key={href} href={href} className="nav-link" aria-current={active(href) ? "page" : undefined}>
              <Icon />
              <span>{label} <span className="nav-sub">{sub}</span></span>
              {badge && pending > 0 && <span className="badge num">{pending}</span>}
            </Link>
          ))}
        </nav>
        {orgs.length > 1 && (
          <div className="sidebar-foot">
            <label>
              Client
              <select value={org?.id} onChange={(e) => setOrg(e.target.value)}>
                {orgs.map((o) => <option key={o.id} value={o.id}>{o.name}</option>)}
              </select>
            </label>
          </div>
        )}
      </aside>
      <main className="main">
        {error ? <div className="empty"><h3>Server offline</h3>{error}</div> : org ? children : null}
      </main>
      <nav className="tabbar" aria-label="Main">
        {NAV.map(({ href, label, icon: Icon, badge }) => (
          <Link key={href} href={href} className="tab" aria-current={active(href) ? "page" : undefined}>
            <Icon />
            {label}
            {badge && pending > 0 && <span className="badge num">{pending}</span>}
          </Link>
        ))}
      </nav>
    </div>
  );
}
