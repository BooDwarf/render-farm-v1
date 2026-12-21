import type { ReactNode } from "react";
import { useDocumentTitle } from "../../utils/useDocumentTitle";
import { PageShell } from "../ui/PageShell";

interface ContentPageProps {
  title: string;
  lead: string;
  /** Narrow column for pages that are mostly text. */
  prose?: boolean;
  children: ReactNode;
}

export function ContentPage({ title, lead, prose = false, children }: ContentPageProps) {
  useDocumentTitle(title);
  return (
    <PageShell>
      <div className="pagehead">
        <h1 className="h1">{title}</h1>
        <p className="lead">{lead}</p>
      </div>
      <div className={prose ? "content prose" : "content"}>{children}</div>
    </PageShell>
  );
}
