import { useState } from 'react';
import { toast } from 'sonner';
import { Download } from 'lucide-react';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { downloadExport, type ExportKind } from '@/lib/download';
import { errorMessage } from '@/lib/errors';

const EXPORTS: { kind: ExportKind; label: string; hint: string }[] = [
  { kind: 'bookings', label: 'Booking log', hint: 'Every stay in the range: guest, rooms, days, people, package, status, charges, paid, balance.' },
  { kind: 'payments', label: 'Payments', hint: 'Cash, UPI, card and bank collections and refunds, with references.' },
  { kind: 'activity-log', label: 'Activity log', hint: 'Who booked, rescheduled, checked in or out, cancelled, took payments or refunds.' },
  { kind: 'revenue', label: 'Revenue', hint: 'Charges owed per day by category.' },
  { kind: 'occupancy', label: 'Occupancy', hint: 'Rooms occupied per day.' },
  { kind: 'food-sales', label: 'Food sales', hint: 'Items sold and revenue (cancelled orders left out).' },
  { kind: 'guests', label: 'New guests', hint: 'Guests added in the range with stays and spend.' },
];

function isoDay(date: Date) {
  const local = new Date(date.getTime() - date.getTimezoneOffset() * 60_000);
  return local.toISOString().slice(0, 10);
}

/** Admin downloads: pick a date range, then Excel or CSV for each report. */
export function ExportsPanel({ only }: { only?: ExportKind[] }) {
  const now = new Date();
  const [from, setFrom] = useState(isoDay(new Date(now.getFullYear(), now.getMonth(), 1)));
  const [to, setTo] = useState(isoDay(now));
  const [busy, setBusy] = useState<string | null>(null);
  const items = only ? EXPORTS.filter((e) => only.includes(e.kind)) : EXPORTS;

  const run = async (kind: ExportKind, format: 'xlsx' | 'csv') => {
    if (!from || !to || from > to) { toast.error("Choose a 'From' date on or before 'To'"); return; }
    setBusy(`${kind}-${format}`);
    try {
      await downloadExport(kind, from, to, format);
    } catch (err) {
      toast.error(errorMessage(err, 'Download failed'));
    } finally {
      setBusy(null);
    }
  };

  return (
    <Card>
      <CardHeader><CardTitle className="text-base">Download Excel / CSV</CardTitle></CardHeader>
      <CardContent className="space-y-4">
        <div className="flex flex-wrap items-end gap-3">
          <div className="space-y-1"><Label>From</Label><Input type="date" value={from} onChange={(e) => setFrom(e.target.value)} /></div>
          <div className="space-y-1"><Label>To</Label><Input type="date" value={to} min={from} onChange={(e) => setTo(e.target.value)} /></div>
        </div>
        <div className="divide-y divide-line rounded-lg border border-line">
          {items.map((item) => (
            <div key={item.kind} className="flex flex-wrap items-center justify-between gap-3 px-4 py-3">
              <div>
                <p className="font-medium text-ink">{item.label}</p>
                <p className="text-xs text-muted">{item.hint}</p>
              </div>
              <div className="flex gap-2">
                <Button size="sm" onClick={() => run(item.kind, 'xlsx')} disabled={!!busy}>
                  <Download className="h-3.5 w-3.5 mr-1" />{busy === `${item.kind}-xlsx` ? 'Preparing…' : 'Excel'}
                </Button>
                <Button size="sm" variant="outline" onClick={() => run(item.kind, 'csv')} disabled={!!busy}>
                  {busy === `${item.kind}-csv` ? 'Preparing…' : 'CSV'}
                </Button>
              </div>
            </div>
          ))}
        </div>
      </CardContent>
    </Card>
  );
}
