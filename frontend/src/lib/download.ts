import api from '@/lib/api';

export type ExportKind = 'bookings' | 'payments' | 'activity-log' | 'revenue' | 'occupancy' | 'food-sales' | 'guests';

/** Download an admin export (Excel or CSV) with the signed-in user's token and save it. */
export async function downloadExport(kind: ExportKind, from: string, to: string, format: 'xlsx' | 'csv' = 'xlsx') {
  let res;
  try {
    res = await api.get<Blob>(`/exports/${kind}`, { params: { from, to, format }, responseType: 'blob' });
  } catch (err) {
    // A blob response hides the server's JSON message; read it so the toast says why.
    const data = (err as { response?: { data?: unknown } })?.response?.data;
    if (data instanceof Blob) {
      try {
        const body = JSON.parse(await data.text());
        if (body?.detail) throw new Error(String(body.detail));
      } catch (inner) {
        if (inner instanceof Error && inner.message) throw inner;
      }
    }
    throw err;
  }
  const header = String(res.headers['content-disposition'] || '');
  const match = /filename="([^"]+)"/.exec(header);
  const name = match?.[1] || `srinamo-${kind}-${from}-${to}.${format}`;
  const url = URL.createObjectURL(res.data);
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}
