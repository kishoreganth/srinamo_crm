import { useEffect, useMemo, useRef, useState } from 'react';
import { ArrowLeft, BedDouble, Bot, CalendarDays, Check, Copy, Phone, Play, UserRound, Users, UtensilsCrossed } from 'lucide-react';
import { toast } from 'sonner';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import { ErrorState } from '@/components/layout/empty-state';
import api from '@/lib/api';
import { navigate } from '@/lib/navigate';
import { useAuthStore } from '@/stores/auth.store';
import {
  uploadEnquiryRecording,
  useConvertEnquiryGuest,
  useEnquiry,
  useReleaseHold,
  useSaveEnquiry,
  type Enquiry,
  type EnquiryRecording,
} from '@/hooks/useEnquiries';
import {
  ENQUIRY_SOURCES,
  ENQUIRY_STATUSES,
  ENQUIRY_TYPES,
  EnquiryForm,
  RecordingUploader,
  enquiryToForm,
  formToBody,
  labelOf,
  stayLength,
  type EnquiryFormValue,
} from './form';
import { AsyncButton } from '@/components/motion/async-button';
import { ConfirmDialog } from '@/components/motion/confirm-dialog';
import { prefersReducedMotion } from '@/components/motion/reduced';
import { errorMessage } from '@/lib/errors';
import { CallRecording, formatDuration } from '@/components/call-parts';
import { displayPhone } from '@/lib/country-codes';
import { cn, formatDateTime, getStatusColor } from '@/lib/utils';

function Player({ enquiryId, recording }: { enquiryId: string; recording: EnquiryRecording }) {
  const audioRef = useRef<HTMLAudioElement>(null);
  const [src, setSrc] = useState('');
  useEffect(() => {
    let url = '';
    let dead = false;
    api.get(`/enquiries/${enquiryId}/recordings/${recording.id}`, { responseType: 'blob' })
      .then((res) => {
        url = URL.createObjectURL(res.data);
        if (!dead) setSrc(url);
      })
      .catch(() => {
        if (!dead) setSrc('');
      });
    return () => {
      dead = true;
      if (url) URL.revokeObjectURL(url);
    };
  }, [enquiryId, recording.id]);
  return (
    <div className="space-y-1">
      <p className="truncate text-sm text-ink">{recording.originalName}</p>
      {src ? (
        <div className="flex items-center gap-2">
          <button type="button" aria-label="Play recording" className="rounded-full border border-line p-2 text-ink" onClick={() => audioRef.current?.play()}>
            <Play className="h-4 w-4" />
          </button>
          <audio ref={audioRef} controls src={src} className="w-full" />
        </div>
      ) : <p className="text-sm text-muted">Recording is not available for this login.</p>}
    </div>
  );
}

const day = (value?: string | null) =>
  value ? new Date(value).toLocaleDateString('en-IN', { weekday: 'short', day: 'numeric', month: 'short' }) : '';

function Fact({ icon: Icon, children }: { icon: typeof CalendarDays; children: React.ReactNode }) {
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-3 py-1 text-xs text-ink">
      <Icon className="h-3.5 w-3.5 text-muted" aria-hidden />
      {children}
    </span>
  );
}

/** Name, how to reach them, what they want and the next step, above the form. */
function Summary({ data, onConvertGuest, convertingGuest, onRelease }: {
  data: Enquiry; onConvertGuest: () => void; convertingGuest: boolean; onRelease: () => void;
}) {
  const [copied, setCopied] = useState(false);
  const digits = (data.phone || '').replace(/\D/g, '');
  const ai = data.source === 'AI_CALL' || data.source === 'AI_CHAT';
  const today = new Date().toISOString().slice(0, 10);
  const follow = data.nextFollowUpAt ? data.nextFollowUpAt.slice(0, 10) : '';
  const open = data.status !== 'CONVERTED' && data.status !== 'LOST';
  const due = open && follow && follow <= today;
  const stay = stayLength((data.preferredCheckIn || '').slice(0, 10), (data.preferredCheckOut || '').slice(0, 10));
  const people = `${data.adults} adult${data.adults === 1 ? '' : 's'}${data.children ? `, ${data.children} child${data.children === 1 ? '' : 'ren'}` : ''}`;

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(`+${digits}`);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      toast.error('Could not copy the number');
    }
  };

  return (
    <Card className="space-y-4 p-4 sm:p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-2">
          <Button type="button" variant="ghost" size="sm" className="-ml-3 text-muted" onClick={() => navigate('/enquiries')}>
            <ArrowLeft className="h-4 w-4" /> Enquiries
          </Button>
          <h1 className="truncate text-xl font-semibold text-ink sm:text-2xl">{data.callerName}</h1>
          <div className="flex flex-wrap items-center gap-2">
            <Badge className={getStatusColor(data.status)}>{labelOf(ENQUIRY_STATUSES, data.status)}</Badge>
            <Badge className="bg-status-neutral text-status-neutral-fg">
              {ai && <Bot className="mr-1 h-3 w-3" aria-hidden />}
              {labelOf(ENQUIRY_SOURCES, data.source)}
            </Badge>
            <Badge className="bg-status-neutral text-status-neutral-fg">{labelOf(ENQUIRY_TYPES, data.enquiryType)}</Badge>
            {due && (
              <Badge className="bg-amber-100 text-amber-900 dark:bg-amber-900/40 dark:text-amber-200">
                {follow < today ? `Follow-up overdue since ${day(follow)}` : 'Follow-up due today'}
              </Badge>
            )}
          </div>
        </div>
        <div className="flex flex-wrap gap-2">
          {digits && (
            <Button asChild variant="outline">
              <a href={`tel:+${digits}`}><Phone className="h-4 w-4" /> Call</a>
            </Button>
          )}
          <Button type="button" variant="outline" disabled={convertingGuest} onClick={onConvertGuest}>
            <UserRound className="h-4 w-4" /> Convert to guest
          </Button>
          <Button type="button" onClick={() => navigate(`/bookings/new?enquiry=${data.id}`)}>Convert to booking</Button>
        </div>
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
        {digits ? (
          <span className="inline-flex items-center gap-2">
            <a href={`tel:+${digits}`} className="font-medium text-ink hover:underline">{displayPhone(data.phone)}</a>
            <button type="button" onClick={copy} className="rounded p-1 text-muted hover:text-ink" aria-label="Copy phone number">
              {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
            </button>
          </span>
        ) : <span className="text-muted">No phone number yet</span>}
        {data.email && <a href={`mailto:${data.email}`} className="text-muted hover:text-ink hover:underline">{data.email}</a>}
      </div>

      <div className="flex flex-wrap gap-2">
        {data.preferredCheckIn && (
          <Fact icon={CalendarDays}>
            {day(data.preferredCheckIn)}
            {data.preferredCheckOut && data.preferredCheckOut.slice(0, 10) !== data.preferredCheckIn.slice(0, 10) ? ` → ${day(data.preferredCheckOut)}` : ''}
            {stay && !stay.warn ? ` · ${stay.text}` : ''}
          </Fact>
        )}
        <Fact icon={Users}>{people}</Fact>
        {data.foodPreference && <Fact icon={UtensilsCrossed}>{data.foodPreference}</Fact>}
      </div>

      {data.hold && (
        <div className="space-y-2 rounded-lg border border-amber-300 bg-amber-50 p-3 sm:p-4 dark:border-amber-700 dark:bg-amber-950/40">
          <div className="flex flex-wrap items-start justify-between gap-2">
            <div className="flex min-w-0 gap-2">
              <BedDouble className="mt-0.5 h-4 w-4 shrink-0 text-amber-700 dark:text-amber-300" aria-hidden />
              <div className="space-y-1">
                <p className="text-sm font-semibold text-ink">
                  Room{data.hold.rooms.length === 1 ? '' : 's'} held, unpaid: {data.hold.rooms.map((r) => `${r.roomNumber} (${r.roomType})`).join(', ')}
                </p>
                <p className="text-sm text-ink">
                  The AI assistant held {data.hold.rooms.length === 1 ? 'this room' : 'these rooms'} on the call
                  {data.hold.since ? ` (${formatDateTime(data.hold.since)})` : ''}. It is not confirmed until payment: call the guest,
                  take payment, then use Convert to booking, which replaces the hold.
                </p>
              </div>
            </div>
            <Button type="button" size="sm" variant="outline" onClick={onRelease}>Release rooms</Button>
          </div>
        </div>
      )}
    </Card>
  );
}

function AiCalls({ calls }: { calls: NonNullable<Enquiry['calls']> }) {
  return (
    <Card className="space-y-4 p-4 sm:p-5">
      <h2 className="flex items-center gap-2 text-base font-semibold text-ink"><Bot className="h-4 w-4 text-muted" aria-hidden /> AI assistant call</h2>
      {calls.map((call) => (
        <div key={call.id} className="space-y-3 border-t border-line pt-3 first:border-t-0 first:pt-0">
          <p className="text-xs text-muted">
            {call.startedAt ? formatDateTime(call.startedAt) : ''}
            {call.durationSec != null ? ` · ${formatDuration(call.durationSec)}` : ''}
          </p>
          {call.shortSummary && <p className="text-sm leading-relaxed text-ink">{call.shortSummary}</p>}
          <CallRecording callId={call.id} state={call.recordingState} />
          <Button type="button" size="sm" variant="outline" className="w-full" onClick={() => navigate(`/calls/${call.id}`)}>
            Transcript and details
          </Button>
        </div>
      ))}
    </Card>
  );
}

export default function EnquiryDetailPage({ enquiryId }: { enquiryId: string }) {
  const { data, isLoading, isError, refetch } = useEnquiry(enquiryId);
  const save = useSaveEnquiry();
  const convertGuest = useConvertEnquiryGuest();
  const releaseHold = useReleaseHold();
  const [releaseOpen, setReleaseOpen] = useState(false);
  const user = useAuthStore((s) => s.user);
  const [form, setForm] = useState<EnquiryFormValue | null>(null);
  const [progress, setProgress] = useState(0);
  const [uploading, setUploading] = useState(false);
  const [dropId, setDropId] = useState('');
  const [leaving, setLeaving] = useState('');
  const draftKey = `enquiry-draft:${enquiryId}`;

  const base = useMemo(() => (data ? enquiryToForm(data) : null), [data]);

  useEffect(() => {
    if (!base) return;
    const next = { ...base };
    const draft = localStorage.getItem(draftKey);
    if (draft) next.notes = draft;
    setForm(next);
  }, [base, draftKey]);

  if (isError) {
    return <div className="p-6"><ErrorState message="Enquiry not found." onRetry={() => refetch()} /></div>;
  }
  if (isLoading || !form || !data || !base) {
    return <div className="mx-auto max-w-6xl space-y-4 p-4 sm:p-6"><Skeleton className="h-40" /><Skeleton className="h-96" /></div>;
  }

  const dirty = JSON.stringify(form) !== JSON.stringify(base);

  const submit = async () => {
    try {
      await save.mutateAsync({ id: enquiryId, body: formToBody(form) });
      localStorage.removeItem(draftKey);
      toast.success('Enquiry updated');
    } catch (err) {
      toast.error(errorMessage(err, 'Could not update the enquiry'));
    }
  };

  const discard = () => {
    localStorage.removeItem(draftKey);
    setForm({ ...base });
  };

  const upload = async (file: File) => {
    setUploading(true);
    setProgress(0);
    try {
      await uploadEnquiryRecording(enquiryId, file, setProgress);
      toast.success('Recording saved');
      refetch();
    } catch (err) {
      toast.error(errorMessage(err, 'Could not save that recording'));
    } finally {
      setUploading(false);
    }
  };

  const remove = async (recordingId: string) => {
    try {
      await api.delete(`/enquiries/${enquiryId}/recordings/${recordingId}`);
      toast.success('Recording removed');
      setDropId('');
      setLeaving(recordingId);
      window.setTimeout(() => {
        setLeaving('');
        refetch();
      }, prefersReducedMotion() ? 0 : 180);
    } catch (err) {
      toast.error(errorMessage(err, 'Only admin can delete a recording'));
    }
  };

  const toGuest = () => convertGuest.mutate(enquiryId, {
    onSuccess: (result) => {
      toast.success(result.created ? 'Guest created' : 'Linked to the existing guest');
      navigate(`/guests/${result.guestId}`);
    },
    onError: (err) => toast.error(errorMessage(err, 'Could not convert to a guest')),
  });

  const calls = data.calls || [];

  return (
    <div className="mx-auto max-w-6xl space-y-4 p-4 sm:p-6">
      <Summary data={data} onConvertGuest={toGuest} convertingGuest={convertGuest.isPending} onRelease={() => setReleaseOpen(true)} />

      {/* On phones the AI call comes right after the summary; on desktop it sits in the side column. */}
      {calls.length > 0 && <div className="lg:hidden"><AiCalls calls={calls} /></div>}

      <div className="grid grid-cols-1 items-start gap-4 lg:grid-cols-3">
        <Card className="p-4 sm:p-6 lg:col-span-2">
          <EnquiryForm
            draftKey={draftKey}
            value={form}
            onChange={setForm}
            staffName={data.takenBy?.name || (data.source === 'AI_CALL' || data.source === 'AI_CHAT' ? 'AI assistant' : user?.name || '')}
            excludeEnquiryId={enquiryId}
            callDetailsOpen={false}
          />
          <div
            className={cn(
              'mt-6 flex flex-wrap items-center justify-between gap-3 rounded-lg border border-line p-3',
              dirty ? 'sticky bottom-4 z-10 bg-surface/95 shadow-lg backdrop-blur' : 'bg-transparent',
            )}
          >
            <p className={cn('text-sm', dirty ? 'font-medium text-ink' : 'text-muted')}>{dirty ? 'Unsaved changes' : 'All changes saved'}</p>
            <div className="flex gap-2">
              {dirty && <Button type="button" variant="ghost" onClick={discard}>Discard</Button>}
              <AsyncButton type="button" onClick={submit} pending={save.isPending} failed={save.isError} disabled={!dirty}>Save</AsyncButton>
            </div>
          </div>
        </Card>

        <div className="space-y-4">
          {calls.length > 0 && <div className="hidden lg:block"><AiCalls calls={calls} /></div>}

          <Card className="space-y-4 p-4 sm:p-5">
            <div>
              <h2 className="text-base font-semibold text-ink">Staff call recordings</h2>
              <p className="text-xs text-muted">Your own call-back recordings for this enquiry.</p>
            </div>
            {data.canPlay === false && <p className="text-sm text-muted">You can play recordings only for calls you took.</p>}
            {data.canPlay !== false && (data.recordings || []).map((row) => (
              <div key={row.id} className={leaving === row.id ? 'motion-leave space-y-2' : 'space-y-2'}>
                <Player enquiryId={enquiryId} recording={row} />
                {user?.role === 'ADMIN' && (
                  <Button type="button" size="sm" variant="outline" onClick={() => setDropId(row.id)}>Delete recording</Button>
                )}
              </div>
            ))}
            <RecordingUploader busy={uploading} progress={progress} onFile={upload} />
          </Card>

          {(data.guestId || data.bookingId) && (
            <Card className="space-y-2 p-4 sm:p-5">
              <h2 className="text-base font-semibold text-ink">Linked</h2>
              {data.guestId && <Button type="button" size="sm" variant="outline" className="w-full" onClick={() => navigate(`/guests/${data.guestId}`)}>Guest profile</Button>}
              {data.bookingId && <Button type="button" size="sm" variant="outline" className="w-full" onClick={() => navigate(`/bookings/${data.bookingId}`)}>Booking</Button>}
            </Card>
          )}
        </div>
      </div>

      <ConfirmDialog
        open={releaseOpen}
        onOpenChange={setReleaseOpen}
        title="Release the held rooms?"
        description="The rooms go back on sale for these dates. The enquiry stays, so you can still follow up."
        confirmLabel="Release rooms"
        pending={releaseHold.isPending}
        onConfirm={() => releaseHold.mutate(data.id, {
          onSuccess: () => {
            setReleaseOpen(false);
            toast.success('Rooms released');
            refetch();
          },
          onError: (err) => toast.error(errorMessage(err, 'Could not release the rooms')),
        })}
      />
      <ConfirmDialog
        open={dropId !== ''}
        onOpenChange={(next) => { if (!next) setDropId(''); }}
        title="Delete this recording?"
        description="The file is removed for every staff login."
        confirmLabel="Delete recording"
        onConfirm={() => { if (dropId) void remove(dropId); }}
      />
    </div>
  );
}
