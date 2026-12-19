import { useDebouncedValue } from '@/hooks/useDebouncedValue';
import { useState } from 'react';
import { Download, PhoneCall, RefreshCw } from 'lucide-react';
import { toast } from 'sonner';
import PageHeader from '@/components/layout/page-header';
import { EmptyState, ErrorState } from '@/components/layout/empty-state';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Input } from '@/components/ui/input';
import { Skeleton } from '@/components/ui/skeleton';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { DIRECTION_LABEL, RECORDING_LABEL, formatDuration } from '@/components/call-parts';
import { activityParams, useCallActivity, useCalls, useRunSync, useSyncRuns, useSyncStatus, type ActivityFilters } from '@/hooks/useCalls';
import { downloadCsv } from '@/lib/download';
import { displayPhone } from '@/lib/country-codes';
import { errorMessage } from '@/lib/errors';
import { navigate } from '@/lib/navigate';
import { formatDateTime } from '@/lib/utils';
import { useAuthStore } from '@/stores/auth.store';

const ACTION_LABEL: Record<string, string> = {
  VIEW: 'Opened transcript',
  PLAY: 'Played recording',
  CREATE: 'Copied from Zoft',
  UPLOAD: 'Recording copied',
  SYNC_NOW: 'Ran sync now',
  EXPORT: 'Exported',
};

const SELECT = 'min-w-[9.5rem] rounded-md border border-line bg-surface py-2 pl-3 pr-8 text-sm text-ink';

function useExport() {
  const [busy, setBusy] = useState(false);
  const run = async (path: string, params: Record<string, string | undefined>, name: string) => {
    setBusy(true);
    try {
      await downloadCsv(path, params, name);
      toast.success('Downloaded. The export is in the call log.');
    } catch (err) {
      toast.error(errorMessage(err, 'Export failed'));
    } finally {
      setBusy(false);
    }
  };
  return { busy, run };
}

function SyncLine() {
  const { data } = useSyncStatus();
  const run = useRunSync();
  if (!data) return null;
  const calls = data.jobs.find((j) => j.name === 'zoft_calls');
  const errors = data.jobs.filter((j) => j.lastError);
  return (
    <div className="flex flex-wrap items-center gap-3 text-sm text-muted">
      {!data.configured ? (
        <span>Zoft is not connected (ZOFT_* settings are empty).</span>
      ) : (
        <span>
          {data.enabled ? `Syncing ${data.assistants} assistant${data.assistants === 1 ? '' : 's'} from Zoft every few minutes.` : 'Automatic sync is off (ZOFT_SYNC_ENABLED).'}
          {calls?.lastSuccessAt ? ` Last calls sync ${formatDateTime(calls.lastSuccessAt)}.` : ''}
          {` ${data.callsInCrm} call${data.callsInCrm === 1 ? '' : 's'} in the CRM.`}
          {typeof calls?.lastResult?.warning === 'string' ? ` ${calls.lastResult.warning}.` : ''}
          {data.recordingsWaiting ? ` ${data.recordingsWaiting} recording(s) waiting.` : ''}
        </span>
      )}
      {errors.length > 0 && <span className="text-red-600 dark:text-red-400">Last error: {errors[0].lastError}</span>}
      {data.configured && (
        <Button
          size="sm"
          variant="outline"
          disabled={run.isPending}
          onClick={() => run.mutate(undefined, {
            onSuccess: (res) => {
              const failed = Object.values(res).find((r) => r && typeof r === 'object' && 'error' in r) as { error?: string } | undefined;
              if (failed?.error) toast.error(failed.error);
              else toast.success('Synced from Zoft');
            },
            onError: (err) => toast.error(errorMessage(err, 'Sync failed')),
          })}
        >
          <RefreshCw className={run.isPending ? 'h-4 w-4 animate-spin' : 'h-4 w-4'} /> Sync now
        </Button>
      )}
    </div>
  );
}

function CallList({ isAdmin }: { isAdmin: boolean }) {
  const [page, setPage] = useState(1);
  const [q, setQ] = useState('');
  const [direction, setDirection] = useState('ALL');
  const [linked, setLinked] = useState('ALL');
  const [from, setFrom] = useState('');
  const [to, setTo] = useState('');
  const searched = useDebouncedValue(q);
  const { data, isLoading, isError, refetch } = useCalls({ page, q: searched, direction, linked, from, to });
  const exporter = useExport();

  if (isLoading) return <Skeleton className="h-96" />;
  if (isError) return <ErrorState message="Could not load calls." onRetry={() => refetch()} />;

  const rows = data?.data ?? [];
  const total = data?.total ?? 0;
  const limit = data?.limit ?? 25;
  const totalPages = Math.max(1, Math.ceil(total / limit));

  return (
    <Card className="p-4">
      <div className="mb-4 flex flex-wrap gap-3">
        <Input className="min-w-[200px] flex-1" placeholder="Search name, number or summary" aria-label="Search calls" value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} />
        <select aria-label="Direction" className="min-w-[9.5rem] rounded-md border border-line bg-surface py-2 pl-3 pr-8 text-sm text-ink" value={direction} onChange={(e) => { setDirection(e.target.value); setPage(1); }}>
          <option value="ALL">All calls</option>
          <option value="inbound">Incoming</option>
          <option value="outbound">Outgoing</option>
        </select>
        <select aria-label="Enquiry" className="min-w-[9.5rem] rounded-md border border-line bg-surface py-2 pl-3 pr-8 text-sm text-ink" value={linked} onChange={(e) => { setLinked(e.target.value); setPage(1); }}>
          <option value="ALL">With or without enquiry</option>
          <option value="yes">Enquiry saved</option>
          <option value="no">No enquiry</option>
        </select>
        <Input type="date" aria-label="From" value={from} onChange={(e) => { setFrom(e.target.value); setPage(1); }} className="w-[150px]" />
        <Input type="date" aria-label="To" value={to} onChange={(e) => { setTo(e.target.value); setPage(1); }} className="w-[150px]" />
        {isAdmin && (
          <Button variant="outline" disabled={exporter.busy} onClick={() => exporter.run('/calls/export.csv', { q, direction, linked, from, to }, 'ai-calls.csv')}>
            <Download className="h-4 w-4" /> CSV
          </Button>
        )}
      </div>
      {rows.length ? (
        <>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>When</TableHead>
                <TableHead>Caller</TableHead>
                <TableHead>Direction</TableHead>
                <TableHead>Length</TableHead>
                <TableHead className="min-w-[16rem]">Summary</TableHead>
                <TableHead>Recording</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map((row) => (
                <TableRow key={row.id} className="cursor-pointer" onClick={() => navigate(`/calls/${row.id}`)}>
                  <TableCell className="whitespace-nowrap">{row.startedAt ? formatDateTime(row.startedAt) : ''}</TableCell>
                  <TableCell>
                    <div className="font-medium text-ink">{row.enquiry?.callerName || row.guest?.name || row.customerName || 'Unknown caller'}</div>
                    <div className="text-xs text-muted">{displayPhone(row.fromNumber || row.enquiry?.phone || '') || 'Number not shared by Zoft'}</div>
                  </TableCell>
                  <TableCell>{DIRECTION_LABEL[row.direction] || row.direction}</TableCell>
                  <TableCell className="whitespace-nowrap">{formatDuration(row.durationSec)}</TableCell>
                  <TableCell className="text-sm text-muted">{row.shortSummary || ''}</TableCell>
                  <TableCell>
                    <Badge className={row.recordingState === 'STORED' ? 'bg-status-available text-status-available-fg' : 'bg-status-neutral text-status-neutral-fg'}>
                      {RECORDING_LABEL[row.recordingState] || row.recordingState}
                    </Badge>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <div className="mt-4 flex items-center justify-between">
            <p className="text-sm text-muted">Showing {(page - 1) * limit + 1} to {Math.min(page * limit, total)} of {total}</p>
            <div className="flex gap-2">
              <Button size="sm" variant="outline" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</Button>
              <Button size="sm" variant="outline" disabled={page >= totalPages} onClick={() => setPage(page + 1)}>Next</Button>
            </div>
          </div>
        </>
      ) : (
        <EmptyState icon={PhoneCall} title="No calls yet" description="Calls the AI assistant answers show up here a few minutes after they end." />
      )}
    </Card>
  );
}

function ActivityLog() {
  const [filters, setFilters] = useState<ActivityFilters>({ page: 1, action: 'ALL', userId: 'ALL', from: '', to: '' });
  const set = (patch: Partial<ActivityFilters>) => setFilters((f) => ({ ...f, ...patch, page: patch.page ?? 1 }));
  const { data, isLoading, isError, refetch } = useCallActivity(filters, true);
  const exporter = useExport();
  if (isError) return <ErrorState message="Could not load the call log." onRetry={() => refetch()} />;
  const rows = data?.data ?? [];
  const total = data?.total ?? 0;
  const totalPages = Math.max(1, Math.ceil(total / (data?.limit ?? 50)));
  return (
    <Card className="p-4">
      <p className="mb-3 text-sm text-muted">Who opened transcripts, played recordings and exported, and what the Zoft sync copied. Rows are never edited.</p>
      <div className="mb-4 flex flex-wrap gap-3">
        <select aria-label="Action" className={SELECT} value={filters.action} onChange={(e) => set({ action: e.target.value })}>
          <option value="ALL">All actions</option>
          {Object.entries(ACTION_LABEL).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
        <select aria-label="Who" className={SELECT} value={filters.userId} onChange={(e) => set({ userId: e.target.value })}>
          <option value="ALL">Everyone</option>
          <option value="SYNC">Zoft sync</option>
          {(data?.staff || []).map((u) => <option key={u.id} value={u.id}>{u.name}</option>)}
        </select>
        <Input type="date" aria-label="From" value={filters.from} onChange={(e) => set({ from: e.target.value })} className="w-[150px]" />
        <Input type="date" aria-label="To" value={filters.to} onChange={(e) => set({ to: e.target.value })} className="w-[150px]" />
        <Button variant="outline" disabled={exporter.busy} onClick={() => exporter.run('/calls/activity.csv', activityParams(filters), 'ai-call-log.csv')}>
          <Download className="h-4 w-4" /> CSV
        </Button>
      </div>
      {isLoading ? <Skeleton className="h-64" /> : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>When</TableHead>
              <TableHead>Who</TableHead>
              <TableHead>What</TableHead>
              <TableHead>Call</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((row) => (
              <TableRow key={row.id} className={row.callId ? 'cursor-pointer' : undefined} onClick={() => { if (row.callId) navigate(`/calls/${row.callId}`); }}>
                <TableCell className="whitespace-nowrap">{row.at ? formatDateTime(row.at) : ''}</TableCell>
                <TableCell>{row.user}</TableCell>
                <TableCell>{ACTION_LABEL[row.action] || row.action}</TableCell>
                <TableCell className="text-sm text-muted">{row.callStartedAt ? formatDateTime(row.callStartedAt) : row.detail}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      <div className="mt-4 flex items-center justify-between">
        <p className="text-sm text-muted">{total} row{total === 1 ? '' : 's'}</p>
        <div className="flex gap-2">
          <Button size="sm" variant="outline" disabled={filters.page <= 1} onClick={() => set({ page: filters.page - 1 })}>Previous</Button>
          <Button size="sm" variant="outline" disabled={filters.page >= totalPages} onClick={() => set({ page: filters.page + 1 })}>Next</Button>
        </div>
      </div>
    </Card>
  );
}

const RESULT_LABEL: Record<string, string> = {
  enquiriesCreated: 'new enquiries', callsCreated: 'new calls', callsUpdated: 'updated calls', legsChanged: 'call-backs',
  recordingsStored: 'recordings copied', callsMissing: 'calls missing', recordingsWaiting: 'recordings waiting',
};

function SyncRuns() {
  const [page, setPage] = useState(1);
  const { data, isLoading, isError, refetch } = useSyncRuns(page, true);
  if (isLoading) return <Skeleton className="h-64" />;
  if (isError) return <ErrorState message="Could not load sync runs." onRetry={() => refetch()} />;
  const rows = data?.data ?? [];
  const totalPages = Math.max(1, Math.ceil((data?.total ?? 0) / (data?.limit ?? 50)));
  return (
    <Card className="p-4">
      <p className="mb-3 text-sm text-muted">Every sync that copied something, failed, warned or was started by hand (kept 180 days). Quiet runs only update the status line.</p>
      <Table>
        <TableHeader>
          <TableRow>
            <TableHead>When</TableHead>
            <TableHead>Job</TableHead>
            <TableHead>Started by</TableHead>
            <TableHead>Result</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((run) => {
            const r = run.result || {};
            const parts = Object.entries(RESULT_LABEL).filter(([k]) => Number(r[k]) > 0).map(([k, label]) => `${r[k]} ${label}`);
            return (
              <TableRow key={run.id}>
                <TableCell className="whitespace-nowrap">{formatDateTime(run.startedAt)}</TableCell>
                <TableCell>{run.job === 'zoft_calls' ? 'Calls and recordings' : 'Enquiries'}</TableCell>
                <TableCell>{run.by}</TableCell>
                <TableCell className={run.error ? 'text-sm text-red-600 dark:text-red-400' : 'text-sm text-muted'}>
                  {run.error || [...parts, typeof r.warning === 'string' ? r.warning : ''].filter(Boolean).join(', ') || 'Nothing new'}
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
      <div className="mt-4 flex justify-end gap-2">
        <Button size="sm" variant="outline" disabled={page <= 1} onClick={() => setPage(page - 1)}>Previous</Button>
        <Button size="sm" variant="outline" disabled={page >= totalPages} onClick={() => setPage(page + 1)}>Next</Button>
      </div>
    </Card>
  );
}

export default function CallsPage() {
  const isAdmin = useAuthStore((s) => s.user?.role === 'ADMIN');
  return (
    <div className="space-y-4 p-4 sm:p-6">
      <PageHeader title="AI calls" description="Calls the Zoft AI assistant answered, with transcripts and recordings." />
      {isAdmin && <SyncLine />}
      {isAdmin ? (
        <Tabs defaultValue="calls">
          <TabsList>
            <TabsTrigger value="calls">Calls</TabsTrigger>
            <TabsTrigger value="log">Call log</TabsTrigger>
            <TabsTrigger value="runs">Sync runs</TabsTrigger>
          </TabsList>
          <TabsContent value="calls" className="mt-4"><CallList isAdmin /></TabsContent>
          <TabsContent value="log" className="mt-4"><ActivityLog /></TabsContent>
          <TabsContent value="runs" className="mt-4"><SyncRuns /></TabsContent>
        </Tabs>
      ) : (
        <CallList isAdmin={false} />
      )}
    </div>
  );
}
