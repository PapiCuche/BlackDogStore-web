/**
 * USED-DEVICES-FLOW — a phone's camera photo, made the size the shop keeps BEFORE it leaves the phone.
 *
 * The server re-encodes every photo from its pixels (no EXIF, GPS or camera data survives: `storefront_media`), keeps
 * at most 2400 px on the long edge, and refuses a file over 8 MB or 40 megapixels. A 48 or 50 MP camera photo hits
 * those limits and, over mobile data, takes long to send only to be shrunk. So a large photo is drawn once at the size
 * the server keeps, oriented as the camera held it, and sent as that:
 *
 *   · decoded with `createImageBitmap(file, { imageOrientation: "from-image" })` where the browser has it, else with
 *     an `<img>` (which applies the EXIF orientation when drawn);
 *   · sent as JPEG 0.9 — unless the original (PNG/WebP) really uses transparency, then as PNG, also resized;
 *   · the canvas, the bitmap and the image are released right after (review N2): a phone keeps little memory for
 *     canvases, and the person may send a dozen photos in a row.
 *
 * Never a gate: a photo that does not need it, a type the browser cannot draw (the server answers for it) or any
 * failure sends the original file untouched. The server's checks stay the authority.
 */

export const UNIT_PHOTO_MAX_EDGE = 2400;
/** Below this size a photo within the edge is sent as it is. */
export const UNIT_PHOTO_RESIZE_ABOVE_BYTES = 4 * 1024 * 1024;
const DRAWABLE = /^image\/(jpeg|png|webp)$/;
const MAY_BE_TRANSPARENT = /^image\/(png|webp)$/;
const LOAD_TIMEOUT_MS = 15_000;

/** The width and height that keep the shape and fit `maxEdge`; never larger than the original. */
export function fittedSize(width: number, height: number, maxEdge = UNIT_PHOTO_MAX_EDGE): { width: number; height: number } {
  const edge = Math.max(width, height);
  if (!(edge > maxEdge)) return { width, height };
  const scale = maxEdge / edge;
  return { width: Math.max(1, Math.round(width * scale)), height: Math.max(1, Math.round(height * scale)) };
}

/** Whether RGBA pixels use transparency (any alpha below 255). */
export function usesTransparency(rgba: ArrayLike<number>): boolean {
  for (let index = 3; index < rgba.length; index += 4) {
    if (rgba[index] < 255) return true;
  }
  return false;
}

/** JPEG 0.9 always, except a picture that really uses transparency: PNG. */
export function outputType(transparent: boolean): { type: "image/jpeg" | "image/png"; extension: "jpg" | "png" } {
  return transparent ? { type: "image/png", extension: "png" } : { type: "image/jpeg", extension: "jpg" };
}

export type Decoded = { source: CanvasImageSource; width: number; height: number; release: () => void };

function loadImage(url: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const image = new Image();
    const timer = setTimeout(() => reject(new Error("timeout")), LOAD_TIMEOUT_MS);
    image.onload = () => { clearTimeout(timer); resolve(image); };
    image.onerror = () => { clearTimeout(timer); reject(new Error("decode")); };
    image.src = url;
  });
}

export async function decode(file: File, url: () => string): Promise<Decoded> {
  if (typeof createImageBitmap === "function") {
    try {
      const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
      return { source: bitmap, width: bitmap.width, height: bitmap.height, release: () => bitmap.close() };
    } catch {
      // An engine without the option (or without this type) falls back to an <img>.
    }
  }
  const image = await loadImage(url());
  return {
    source: image, width: image.naturalWidth, height: image.naturalHeight,
    release: () => { image.onload = null; image.onerror = null; image.src = ""; },
  };
}

export async function prepareUnitPhoto(file: File): Promise<File> {
  if (!DRAWABLE.test(file.type)) return file;
  if (typeof document === "undefined" || typeof URL === "undefined" || typeof URL.createObjectURL !== "function") {
    return file;
  }
  let url = "";
  let decoded: Decoded | null = null;
  let canvas: HTMLCanvasElement | null = null;
  try {
    decoded = await decode(file, () => (url = URL.createObjectURL(file)));
    const { width, height } = decoded;
    const target = fittedSize(width, height);
    const resized = target.width !== width;
    if (!resized && file.size <= UNIT_PHOTO_RESIZE_ABOVE_BYTES) return file;
    canvas = document.createElement("canvas");
    canvas.width = target.width;
    canvas.height = target.height;
    const context = canvas.getContext("2d");
    if (!context) return file;
    context.drawImage(decoded.source, 0, 0, target.width, target.height);
    const transparent = MAY_BE_TRANSPARENT.test(file.type)
      && usesTransparency(context.getImageData(0, 0, target.width, target.height).data);
    // A transparent picture within the edge gains nothing from a PNG re-encode: sent as it is.
    if (transparent && !resized) return file;
    const { type, extension } = outputType(transparent);
    const drawn = canvas;
    const blob = await new Promise<Blob | null>((resolve) => drawn.toBlob(resolve, type, 0.9));
    if (!blob || (blob.size >= file.size && !resized)) return file;
    const base = file.name.replace(/\.[^.]+$/, "") || "foto";
    return new File([blob], `${base}.${extension}`, { type, lastModified: Date.now() });
  } catch {
    return file;
  } finally {
    decoded?.release();
    if (canvas) { canvas.width = 0; canvas.height = 0; }
    if (url) URL.revokeObjectURL(url);
  }
}
