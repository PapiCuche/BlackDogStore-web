/**
 * R25 · IMAGE-CREDITS-01 (D-PRC-9) — «Créditos de imágenes»: every picture the shop shows whose licence requires
 * attribution (CC BY / CC BY-SA), with its model, colour, author, licence and source. Cards and lists are too small
 * for a caption under each picture; the footer links here. `null` = the read failed, said as such (never «none»).
 */
import Link from "next/link";

import type { PublicImageCredit } from "../lib/image-credits";
import { ImageCreditCaption } from "./ImageCreditCaption";

export function ImageCreditsList({ credits }: { credits: PublicImageCredit[] | null }) {
  return (
    <main className="bg-background text-foreground">
      <article className="v3-container max-w-3xl px-4 py-14 sm:px-6 lg:py-20">
        <h1 className="font-display text-3xl font-bold text-balance">Créditos de imágenes</h1>
        <p className="mt-3 text-sm text-muted">
          Algunas fotos de esta tienda se usan con licencias Creative Commons que piden nombrar a su autor. Aquí está
          el crédito de cada una, con su licencia y la página de donde proviene.
        </p>
        {credits === null ? (
          <p role="status" className="mt-8 text-sm text-muted">
            No se pudieron leer los créditos en este momento. Vuelve a intentarlo más tarde.
          </p>
        ) : credits.length === 0 ? (
          <p className="mt-8 text-sm text-muted">Por ahora no hay imágenes con créditos.</p>
        ) : (
          <ul className="mt-8 divide-y divide-bd-border border-y border-bd-border">
            {credits.map((row) => (
              <li key={`${row.model_slug ?? row.model_name}:${row.url}`} className="py-4">
                <p className="text-sm font-semibold">
                  {row.model_slug ? (
                    <Link href={`/modelo/${encodeURIComponent(row.model_slug)}`} className="underline underline-offset-4 hover:no-underline">
                      {row.model_name}
                    </Link>
                  ) : row.model_name}
                  {row.colour ? <span className="font-normal text-muted"> · {row.colour}</span> : null}
                </p>
                <ImageCreditCaption credit={row.credit} className="mt-1" />
              </li>
            ))}
          </ul>
        )}
      </article>
    </main>
  );
}
