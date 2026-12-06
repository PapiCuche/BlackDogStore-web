/**
 * TRADE-IN V2 · F — a condition photo made small enough to send BEFORE it leaves the phone.
 *
 * The proxy accepts at most 1 MiB per request on this route (the general limit; raising it is a change of `deploy/`
 * with its own GO), and the server keeps at most 1600 px anyway. So the photo is drawn at up to 1600 px (oriented as
 * the camera held it) and encoded as JPEG, stepping the quality — and then the size — down until it fits
 * `TRADE_IN_PHOTO_TARGET_BYTES`. Never a gate: any failure sends the original and the server answers (413 if too
 * large). The server re-encodes every photo from its pixels: no EXIF or GPS survives there, whatever arrives.
 */
import { decode, fittedSize } from "../../lib/unit-photo-prepare";

export const TRADE_IN_PHOTO_TARGET_BYTES = 900 * 1024;
const EDGES = [1600, 1200, 900];
const QUALITIES = [0.85, 0.72, 0.6];
const DRAWABLE = /^image\/(jpeg|png|webp)$/;

export async function prepareTradeInPhoto(file: File): Promise<File> {
  if (!DRAWABLE.test(file.type)) return file;
  if (typeof document === "undefined" || typeof URL === "undefined" || typeof URL.createObjectURL !== "function") {
    return file;
  }
  let url = "";
  let decoded: Awaited<ReturnType<typeof decode>> | null = null;
  let canvas: HTMLCanvasElement | null = null;
  try {
    decoded = await decode(file, () => (url = URL.createObjectURL(file)));
    canvas = document.createElement("canvas");
    let best: Blob | null = null;
    for (const edge of EDGES) {
      const target = fittedSize(decoded.width, decoded.height, edge);
      canvas.width = target.width;
      canvas.height = target.height;
      const context = canvas.getContext("2d");
      if (!context) return file;
      context.drawImage(decoded.source, 0, 0, target.width, target.height);
      for (const quality of QUALITIES) {
        const drawn = canvas;
        const blob = await new Promise<Blob | null>((resolve) => drawn.toBlob(resolve, "image/jpeg", quality));
        if (!blob) continue;
        if (!best || blob.size < best.size) best = blob;
        if (blob.size <= TRADE_IN_PHOTO_TARGET_BYTES) {
          return new File([blob], "foto.jpg", { type: "image/jpeg", lastModified: Date.now() });
        }
      }
    }
    return best && best.size < file.size ? new File([best], "foto.jpg", { type: "image/jpeg", lastModified: Date.now() }) : file;
  } catch {
    return file;
  } finally {
    decoded?.release();
    if (canvas) { canvas.width = 0; canvas.height = 0; }
    if (url) URL.revokeObjectURL(url);
  }
}
