/**
 * R25 · IMAGE-CREDITS-01 (D-PRC-9) — the credit of the picture on show, under it: author (as the shop wrote it),
 * licence (linked to its deed) and source (linked to the page it came from); a BY-SA picture also says that the
 * adaptation is shared under the same licence. Nothing when the picture needs no credit (`credit` null).
 *
 * Links open in another tab without passing this page along (`noopener noreferrer nofollow`) and say so to a screen
 * reader. Colours are the theme's tokens (`text-muted`, `text-foreground`), so it reads in light and dark, in the V3
 * pages and inside the V4 block alike.
 */
import {
  CREDIT_LINK_REL, SHARE_ALIKE_NOTICE, licenceHref, sourceHref, type ImageCredit,
} from "../lib/image-credits";

/** An attribution that already names what it is («Autor: …», «Foto: …») is shown as written; otherwise «Foto: …». */
const LABELLED = /^\s*(?:autor|autora|autores|foto|fotograf[ií]a|cr[eé]ditos?|by)\s*:/i;

const LINK_CLASS = "font-medium text-foreground underline underline-offset-2 hover:no-underline";

function NewTab() {
  return <span className="sr-only"> (abre en otra pestaña)</span>;
}

export function ImageCreditCaption({ credit, className = "" }: { credit: ImageCredit | null | undefined; className?: string }) {
  if (!credit) return null;
  const licence = licenceHref(credit);
  const source = sourceHref(credit);
  const author = credit.author_text.trim();
  return (
    <p data-testid="image-credit" className={`text-xs leading-relaxed text-muted break-words ${className}`}>
      {author ? <span>{LABELLED.test(author) ? author : `Foto: ${author}`}</span> : null}
      {author ? <span aria-hidden="true"> · </span> : null}
      <span>
        Licencia{" "}
        {licence ? (
          <a href={licence} target="_blank" rel={CREDIT_LINK_REL} className={LINK_CLASS}>
            {credit.license_name}<NewTab />
          </a>
        ) : credit.license_name}
      </span>
      {source ? (
        <>
          <span aria-hidden="true"> · </span>
          <a href={source} target="_blank" rel={CREDIT_LINK_REL} className={LINK_CLASS}>
            Fuente<NewTab />
          </a>
        </>
      ) : null}
      {credit.share_alike ? <span className="block">{SHARE_ALIKE_NOTICE}</span> : null}
    </p>
  );
}
