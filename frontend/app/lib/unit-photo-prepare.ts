/**
 * USED-DEVICES-FLOW — a phone's camera photo, made the size the shop keeps BEFORE it leaves the phone.
 *
 * The server re-encodes every photo from its pixels (no EXIF, GPS or camera data survives: `storefront_media`), keeps
 * at most 2400 px on the long edge, and refuses a file over 8 MB or 40 megapixels. A 48 or 50 MP camera photo hits
 * those limits and, over mobile data, takes long to send only to be shrunk. So a large photo is drawn once on a canvas
 * at the size the server keeps (the browser applies the EXIF orientation when it draws an image) and sent as that.
 *
 * Never a gate: a photo that does not need it, a type the browser cannot draw (the server answers for it) or any
 * failure sends the original file untouched. The server's checks stay the authority.
 */

export const UNIT_PHOTO_MAX_EDGE = 2400;
/** Below this size a photo within the edge is sent as it is. */
export const UNIT_PHOTO_RESIZE_ABOVE_BYTES = 4 * 1024 * 1024;
const DRAWABLE = /^image\/(jpeg|png|webp)$/;
const LOAD_TIMEOUT_MS = 15_000;

/** The width and height that keep the shape and fit `maxEdge`; never larger than the original. */
export function fittedSize(width: number, height: number, maxEdge = UNIT_PHOTO_MAX_EDGE): { width: number; height: number } {
  const edge = Math.max(width, height);
  if (!(edge > maxEdge)) return { width, height };
  const scale = maxEdge / edge;
  return { width: Math.max(1, Math.round(width * scale)), height: Math.max(1, Math.round(height * scale)) };
}

function load(url: string): Promise<HTMLImageElement> {
  return new Promise((resolve, reject) => {
    const image = new Image();
    const timer = setTimeout(() => reject(new Error("timeout")), LOAD_TIMEOUT_MS);
    image.onload = () => { clearTimeout(timer); resolve(image); };
    image.onerror = () => { clearTimeout(timer); reject(new Error("decode")); };
    image.src = url;
  });
}

export async function prepareUnitPhoto(file: File): Promise<File> {
  if (!DRAWABLE.test(file.type)) return file;
  if (typeof document === "undefined" || typeof URL === "undefined" || typeof URL.createObjectURL !== "function") {
    return file;
  }
  let url = "";
  try {
    url = URL.createObjectURL(file);
    const image = await load(url);
    const { naturalWidth: width, naturalHeight: height } = image;
    const target = fittedSize(width, height);
    if (target.width === width && file.size <= UNIT_PHOTO_RESIZE_ABOVE_BYTES) return file;
    const canvas = document.createElement("canvas");
    canvas.width = target.width;
    canvas.height = target.height;
    const context = canvas.getContext("2d");
    if (!context) return file;
    context.drawImage(image, 0, 0, target.width, target.height);
    const type = file.type === "image/png" ? "image/png" : "image/jpeg";
    const blob = await new Promise<Blob | null>((resolve) => canvas.toBlob(resolve, type, 0.9));
    if (!blob || (blob.size >= file.size && target.width === width)) return file;
    const base = file.name.replace(/\.[^.]+$/, "") || "foto";
    return new File([blob], `${base}.${type === "image/png" ? "png" : "jpg"}`, { type, lastModified: Date.now() });
  } catch {
    return file;
  } finally {
    if (url) URL.revokeObjectURL(url);
  }
}
