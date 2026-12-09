import { useState } from 'react';
import { Mail, Send } from 'lucide-react';
import { toast } from 'sonner';
import PageHeader from '@/components/layout/page-header';
import { EmptyState, ErrorState } from '@/components/layout/empty-state';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Skeleton } from '@/components/ui/skeleton';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { emailPreviewHtml, useEmailStatus, useEmails, useResendEmail, useSendTestEmail, type EmailRow } from '@/hooks/useEmails';
import { errorMessage } from '@/lib/errors';
import { navigate } from '@/lib/navigate';
import { formatDateTime } from '@/lib/utils';

const KIND_LABEL: Record<string, string> = {
  'booking-confirmation': 'Booking confirmation',
  'checkin-reminder': 'Day-before reminder',
  'call-alert': 'New call alert',
  'reservation-alert': 'Reservation held',
  'booking-change': 'Booking change by guest',
  test: 'Test',
};

const STATUS_CLASS: Record<string, string> = {
  SENT: 'bg-status-available text-status-available-fg',
  PENDING: 'bg-status-cleaning text-status-cleaning-fg',
  FAILED: 'bg-status-maintenance text-status-maintenance-fg',
  SKIPPED: 'bg-status-neutral text-status-neutral-fg',
};

const SELECT = 'min-w-[9.5rem] rounded-md border border-line bg-surface py-2 pl-3 pr-8 text-sm text-ink';

function StatusLine() {
  const { data } = useEmailStatus();
  const test = useSendTestEmail();
  const [to, setTo] = useState('');
  if (!data) return null;
  const notes = [
    data.enabled ? (data.configured ? 'Emails are on.' : 'Emails are on, but the Zoft email flow is not set up (ZOFT_EMAIL_* settings).') : 'Emails are off (EMAIL_ENABLED=false): they are logged as skipped.',
    data.testMode ? 'Test mode: every email goes to the test inbox, and the subject says who it was for.' : '',
    data.callAlertsTo ? `New-call alerts go to ${data.callAlertsTo}.` : 'Set the resort email in Settings > Resort info to receive new-call alerts.',
  ].filter(Boolean);
  return (
    <Card className="space-y-3 p-4">
      {notes.map((n) => <p key={n} className="text-sm text-muted">{n}</p>)}
      <div className="flex flex-wrap gap-2">
        <Input className="w-full sm:w-auto sm:min-w-[220px] sm:flex-1" type="email" placeholder="Test address (blank = resort email)" aria-label="Test address" value={to} onChange={(e) => setTo(e.target.value)} />
        <Button
          variant="outline"
          disabled={test.isPending}
          onClick={() => test.mutate(to.trim(), {
            onSuccess: (row) => (row.status === 'SENT' ? toast.success('Test email sent') : toast.error(row.error || `Test email ${row.status.toLowerCase()}`)),
            onError: (err) => toast.error(errorMessage(err, 'Could not send the test email')),
          })}
        >
          <Send className="h-4 w-4" /> Send test email
        </Button>
      </div>
    </Card>
  );
}

function related(row: EmailRow) {
  if (row.relatedType === 'BOOKING' && row.relatedId) return { label: 'Booking', path: `/bookings/${row.relatedId}` };
  if (row.relatedType === 'VoiceCall' && row.relatedId) return { label: 'Call', path: `/calls/${row.relatedId}` };
  return null;
}

export default function EmailsPage() {
  const [filters, setFilters] = useState({ page: 1, kind: 'ALL', status: 'ALL' });
  const { data, isLoading, isError, refetch } = useEmails(filters);
  const resend = useResendEmail();
  const [preview, setPreview] = useState<{ subject: string; html: string } | null>(null);

  const open = async (row: EmailRow) => {
    try {
      setPreview({ subject: row.subject, html: await emailPreviewHtml(row.id) });
    } catch (err) {
      toast.error(errorMessage(err, 'Could not open the email'));
    }
  };

  const rows = data?.data ?? [];
  const total = data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / (data?.limit ?? 25)));
  return (
    <div className="space-y-4 p-4 sm:p-6">
      <PageHeader title="Emails" description="Booking confirmations, day-before reminders and new-call alerts the CRM sent through Zoft." />
      <StatusLine />
      <Card className="p-4">
        <div className="mb-4 flex flex-wrap gap-3">
          <select aria-label="Kind" className={SELECT} value={filters.kind} onChange={(e) => setFilters({ ...filters, kind: e.target.value, page: 1 })}>
            <option value="ALL">All emails</option>
            {Object.entries(KIND_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
          </select>
          <select aria-label="Status" className={SELECT} value={filters.status} onChange={(e) => setFilters({ ...filters, status: e.target.value, page: 1 })}>
            <option value="ALL">Any status</option>
            {['SENT', 'PENDING', 'FAILED', 'SKIPPED'].map((s) => <option key={s} value={s}>{s.charAt(0) + s.slice(1).toLowerCase()}</option>)}
          </select>
        </div>
        {isLoading ? <Skeleton className="h-64" /> : isError ? <ErrorState message="Could not load emails." onRetry={() => refetch()} /> : rows.length ? (
          <>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>When</TableHead>
                  <TableHead>Email</TableHead>
                  <TableHead>To</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead className="min-w-[12rem]">Subject</TableHead>
                  <TableHead />
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map((row) => {
                  const link = related(row);
                  return (
                    <TableRow key={row.id}>
                      <TableCell className="whitespace-nowrap">{row.createdAt ? formatDateTime(row.createdAt) : ''}</TableCell>
                      <TableCell>{KIND_LABEL[row.kind] || row.kind}</TableCell>
                      <TableCell className="text-sm">
                        {row.intendedTo || '—'}
                        {row.toEmail && row.toEmail !== row.intendedTo && <div className="text-xs text-muted">sent to test inbox</div>}
                      </TableCell>
                      <TableCell>
                        <Badge className={STATUS_CLASS[row.status] || STATUS_CLASS.SKIPPED}>{row.status.charAt(0) + row.status.slice(1).toLowerCase()}</Badge>
                        {row.error && <div className="mt-1 max-w-[16rem] text-xs text-muted">{row.error}</div>}
                      </TableCell>
                      <TableCell className="text-sm">{row.subject}</TableCell>
                      <TableCell>
                        <div className="flex flex-wrap gap-2">
                          <Button size="sm" variant="outline" onClick={() => open(row)}>View</Button>
                          {link && <Button size="sm" variant="outline" onClick={() => navigate(link.path)}>{link.label}</Button>}
                          {(row.status === 'FAILED' || row.status === 'SKIPPED') && (
                            <Button
                              size="sm"
                              variant="outline"
                              disabled={resend.isPending}
                              onClick={() => resend.mutate(row.id, {
                                onSuccess: (again) => (again.status === 'SENT' ? toast.success('Sent again') : toast.error(again.error || `Email ${again.status.toLowerCase()}`)),
                                onError: (err) => toast.error(errorMessage(err, 'Could not send it again')),
                              })}
                            >
                              Send again
                            </Button>
                          )}
                        </div>
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
            <div className="mt-4 flex items-center justify-between">
              <p className="text-sm text-muted">{total} email{total === 1 ? '' : 's'}</p>
              <div className="flex gap-2">
                <Button size="sm" variant="outline" disabled={filters.page <= 1} onClick={() => setFilters({ ...filters, page: filters.page - 1 })}>Previous</Button>
                <Button size="sm" variant="outline" disabled={filters.page >= totalPages} onClick={() => setFilters({ ...filters, page: filters.page + 1 })}>Next</Button>
              </div>
            </div>
          </>
        ) : (
          <EmptyState icon={Mail} title="No emails yet" description="Emails appear here when a booking is made, the day before arrival, and when the AI assistant finishes a call." />
        )}
      </Card>
      <Dialog open={preview !== null} onOpenChange={(next) => { if (!next) setPreview(null); }}>
        <DialogContent className="max-w-2xl">
          <DialogHeader><DialogTitle>{preview?.subject}</DialogTitle></DialogHeader>
          {/* Sandboxed: the CRM's own template, shown without scripts or outside requests. */}
          {preview && <iframe title="Email preview" sandbox="" srcDoc={preview.html} className="h-[70vh] w-full rounded-md border border-line bg-white" />}
        </DialogContent>
      </Dialog>
    </div>
  );
}
