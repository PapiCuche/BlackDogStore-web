import type { Metadata } from "next";
import { ImageCreditsList } from "../components/ImageCreditsList";
import { canonical } from "../lib/canonical";
import { IMAGE_CREDITS_PATH, fetchImageCredits } from "../lib/image-credits";

/** R25 · IMAGE-CREDITS-01 — read on every request: the credits are the requesting shop's (multi-tenant). */
export const dynamic = "force-dynamic";

export async function generateMetadata(): Promise<Metadata> {
  return {
    title: "Créditos de imágenes",
    description: "Autor, licencia y fuente de las fotos de la tienda que se usan con licencias Creative Commons.",
    alternates: await canonical(IMAGE_CREDITS_PATH),
  };
}

export default async function ImageCreditsPage() {
  return <ImageCreditsList credits={await fetchImageCredits()} />;
}
