import axios from 'axios';

function fieldLabel(field: unknown): string {
  return String(field).replace(/([a-z])([A-Z])/g, '$1 $2').replace(/^./, (c) => c.toUpperCase());
}

/**
 * The message to show for a failed API call. Uses the backend's `detail`
 * (a sentence for 400/403/404/409, a field list for 422) and falls back to
 * the caller's wording when the server gave nothing usable.
 */
export function errorMessage(err: unknown, fallback: string): string {
  if (!axios.isAxiosError(err)) return fallback;
  if (!err.response) return `${fallback}: the server could not be reached`;
  const detail = (err.response.data as { detail?: unknown } | undefined)?.detail;
  if (typeof detail === 'string' && detail.trim()) return detail;
  if (Array.isArray(detail) && detail.length) {
    const first = detail[0] as { loc?: unknown[]; msg?: string };
    const field = first.loc?.length ? first.loc[first.loc.length - 1] : undefined;
    if (first.msg) return field && field !== 'body' ? `${fieldLabel(field)}: ${first.msg}` : first.msg;
  }
  if (err.response.status >= 500) return `${fallback} (server error)`;
  return fallback;
}

/** Toast the outcome of a WhatsApp send. The outbox status says whether it really went. */
export function sendResultToast(
  result: { message?: { status?: string } } | undefined,
  label: string,
  toast: { success: (m: string) => unknown; error: (m: string) => unknown; message: (m: string) => unknown },
): void {
  const status = result?.message?.status;
  if (status === 'SENT') toast.success(`${label} sent`);
  else if (status === 'FAILED') toast.error(`${label} failed`);
  else if (status === 'SKIPPED') toast.message(`${label} not sent (WhatsApp off or n8n not connected)`);
  else toast.success(`${label} queued`);
}
