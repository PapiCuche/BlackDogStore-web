import Link from "next/link";

/**
 * Whether `href` is a path of THIS site. Mirrors `safeHref` (markdown-lite):
 * browsers drop tabs and line breaks inside a URL and read `\` as `/`, so
 * `/\evil.example` or `/<tab>/evil.example` is `//evil.example`, another site
 * — SEC-INFRA-01.
 */
function isSitePath(href: string): boolean {
  const seen = href.trim().replace(/[\u0000-\u001F\u007F]+/g, "");
  return seen.startsWith("/") && !seen.startsWith("//") && !seen.startsWith("/\\");
}

/**
 * A link whose destination the STORE wrote — a campaign's button, a policy, a
 * map. Inside the site it is a client-side navigation; anywhere else it opens
 * apart and tells the other site nothing about where the visitor came from.
 */
export function StoreLink({ href, children, className }: {
  href: string; children: React.ReactNode; className?: string;
}) {
  if (isSitePath(href)) {
    return <Link href={href} className={className}>{children}</Link>;
  }
  // `tel:`/`mailto:` hand over to another app; everything else leaves the site.
  const leavesTheSite = /^https?:/i.test(href) || href.trim().startsWith("/");
  return (
    <a
      href={href}
      className={className}
      {...(leavesTheSite ? { target: "_blank", rel: "noopener noreferrer" } : {})}
    >
      {children}
    </a>
  );
}
