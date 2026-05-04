const rawBase = process.env.NEXT_PUBLIC_API_URL || "/api";

export const API_BASE_URL = rawBase.replace(/\/$/, "");

export function apiUrl(path: string): string {
  const normalizedPath = path.startsWith("/") ? path : `/${path}`;
  return `${API_BASE_URL}${normalizedPath}`;
}

export function assetUrl(path?: string | null): string | null {
  if (!path) {
    return null;
  }
  if (path.startsWith("http://") || path.startsWith("https://")) {
    return path;
  }
  if (API_BASE_URL.startsWith("http://") || API_BASE_URL.startsWith("https://")) {
    const base = new URL(API_BASE_URL);
    return `${base.origin}${path.startsWith("/") ? path : `/${path}`}`;
  }
  return path;
}
