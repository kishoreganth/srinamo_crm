import { useState } from 'react';
import {
  ArrowLeft,
  Bot,
  CalendarDays,
  Check,
  ChevronDown,
  CircleAlert,
  CircleCheck,
  CircleHelp,
  CircleX,
  Copy,
  FlaskConical,
  Hourglass,
  Phone,
  PhoneIncoming,
  PhoneOutgoing,
  UserRound,
  Users,
  UtensilsCrossed,
} from 'lucide-react';
import { toast } from 'sonner';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import { ErrorState } from '@/components/layout/empty-state';
import { CallRecording, DIRECTION_LABEL, RECORDING_LABEL, Transcript, formatDuration } from '@/components/call-parts';
import { useCall, useCallAudit, useCreateEnquiryFromCall, type CallAction, type VoiceCallDetail } from '@/hooks/useCalls';
import { errorMessage } from '@/lib/errors';
import { displayPhone } from '@/lib/country-codes';
import { navigate } from '@/lib/navigate';
import { cn, formatDateTime, getStatusColor } from '@/lib/utils';
import { useAuthStore } from '@/stores/auth.store';
import { ENQUIRY_STATUSES, ENQUIRY_TYPES, labelOf, stayLength } from '@/pages/enquiries/form';

const ACTION_LABEL: Record<string, string> = {
  VIEW: 'Opened transcript',
  PLAY: 'Played recording',
  CREATE: 'Copied from Zoft',
  UPLOAD: 'Recording copied',
  EXPORT: 'Exported',
  LINK: 'Created its enquiry',
};

const DETAIL_LABEL: Record<string, string> = {
  name: 'Name', phone: 'Phone', email: 'Email', what_for: 'What for', date_wanted: 'Date wanted',
  number_of_days: 'Days', adults: 'Adults', children: 'Children', number_of_guests: 'Guests',
  food_preference: 'Food', language: 'Language', details: 'Details', phone_number: 'Phone number',
};

const PHONE_KEYS = new Set(['phone', 'phone_number']);

type OutcomeStatus = NonNullable<CallAction['outcome']>['status'];

const OUTCOME: Record<OutcomeStatus, { label: string; icon: typeof CircleCheck; dot: string; badge: string }> = {
  done: {
    label: 'Done',
    icon: CircleCheck,
    dot: 'bg-status-available text-status-available-fg',
    badge: 'bg-status-available text-status-available-fg',
  },
  held: {
    label: 'Not done',
    icon: Hourglass,
    dot: 'bg-amber-100 text-amber-800 dark:bg-amber-900/50 dark:text-amber-200',
    badge: 'bg-amber-100 text-amber-900 dark:bg-amber-900/40 dark:text-amber-200',
  },
  failed: {
    label: 'Failed',
    icon: CircleX,
    dot: 'bg-red-100 text-red-700 dark:bg-red-950/60 dark:text-red-300',
    badge: 'bg-red-100 text-red-800 dark:bg-red-950/60 dark:text-red-200',
  },
  unknown: {
    label: 'No reply',
    icon: CircleHelp,
    dot: 'bg-status-neutral text-status-neutral-fg',
    badge: 'bg-status-neutral text-status-neutral-fg',
  },
};

const DIRECTION_ICON: Record<string, typeof Phone> = {
  inbound: PhoneIncoming,
  outbound: PhoneOutgoing,
  playground: FlaskConical,
};

const day = (value?: string | null) =>
  value ? new Date(value).toLocaleDateString('en-IN', { weekday: 'short', day: 'numeric', month: 'short' }) : '';

const sentence = (value: string) => value.charAt(0).toUpperCase() + value.slice(1);

function Fact({ icon: Icon, children }: { icon: typeof CalendarDays; children: React.ReactNode }) {
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border border-line bg-surface px-3 py-1 text-xs text-ink">
      <Icon className="h-3.5 w-3.5 text-muted" aria-hidden />
      {children}
    </span>
  );
}

function Row({ label, children, mono, compact }: { label: string; children: React.ReactNode; mono?: boolean; compact?: boolean }) {
  return (
    <div className={cn('grid gap-x-3 py-1.5 text-sm', compact ? 'grid-cols-[5.25rem_minmax(0,1fr)]' : 'grid-cols-[6.5rem_minmax(0,1fr)]')}>
      <dt className="text-muted">{label}</dt>
      <dd className={cn('break-words text-ink', mono && 'break-all font-mono text-xs leading-5')}>{children}</dd>
    </div>
  );
}

function SectionTitle({ children, aside }: { children: React.ReactNode; aside?: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-center justify-between gap-2">
      <h2 className="text-base font-semibold text-ink">{children}</h2>
      {aside}
    </div>
  );
}

function CopyButton({ text, label }: { text: string; label: string }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1500);
    } catch {
      toast.error('Could not copy');
    }
  };
  return (
    <button type="button" onClick={copy} className="rounded p-1 text-muted hover:text-ink" aria-label={label} title={label}>
      {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
    </button>
  );
}

function ActionDetails({ details }: { details: unknown }) {
  if (details && typeof details === 'object' && !Array.isArray(details)) {
    const entries = Object.entries(details as Record<string, unknown>).filter(([k, v]) => !k.startsWith('callContext') && v !== '' && v != null);
    if (!entries.length) return null;
    return (
      <dl className="mt-2 divide-y divide-line rounded-md border border-line bg-tint px-3">
        {entries.map(([k, v]) => (
          <Row key={k} label={DETAIL_LABEL[k] || k} compact>
            {typeof v === 'object'
              ? JSON.stringify(v)
              : PHONE_KEYS.has(k) ? <span className="whitespace-nowrap">{displayPhone(String(v)) || String(v)}</span> : String(v)}
          </Row>
        ))}
      </dl>
    );
  }
  const text = String(details ?? '').trim();
  return text ? <p className="mt-2 whitespace-pre-wrap rounded-md bg-tint px-3 py-2 text-sm text-ink">{text}</p> : null;
}

/** One step per tool the assistant used, with whether it went through. */
function AiActions({ actions }: { actions: CallAction[] }) {
  const [open, setOpen] = useState<number | null>(null);
  return (
    <Card className="space-y-4 p-4 sm:p-5">
      <SectionTitle>What the AI did</SectionTitle>
      <ol className="relative space-y-4">
        {actions.map((action, i) => {
          const status: OutcomeStatus = action.outcome?.status || 'unknown';
          const style = OUTCOME[status];
          const Icon = style.icon;
          const note = (action.outcome?.note || '').replace(/^Not done:\s*/i, '');
          const showNote = note && status !== 'done';
          const expanded = open === i || actions.length === 1;
          return (
            <li key={i} className="relative flex gap-3">
              {i < actions.length - 1 && <span className="absolute left-[13px] top-8 h-[calc(100%-1rem)] w-px bg-line" aria-hidden />}
              <span className={cn('relative z-10 flex h-7 w-7 shrink-0 items-center justify-center rounded-full', style.dot)} aria-hidden>
                <Icon className="h-4 w-4" />
              </span>
              <div className="min-w-0 flex-1 pt-0.5">
                <div className="flex flex-wrap items-center gap-2">
                  <p className="text-sm font-medium text-ink">{action.what}</p>
                  <Badge className={style.badge}>{style.label}</Badge>
                </div>
                {showNote && <p className="mt-1 text-sm text-muted">{sentence(note)}.</p>}
                {actions.length > 1 ? (
                  <button
                    type="button"
                    className="mt-1 inline-flex items-center gap-1 text-xs text-muted hover:text-ink"
                    aria-expanded={expanded}
                    onClick={() => setOpen(expanded ? null : i)}
                  >
                    <ChevronDown className={cn('h-3.5 w-3.5 transition-transform', expanded && 'rotate-180')} aria-hidden />
                    {expanded ? 'Hide what it sent' : 'What it sent'}
                  </button>
                ) : null}
                {expanded && <ActionDetails details={action.details} />}
              </div>
            </li>
          );
        })}
      </ol>
    </Card>
  );
}

/** The enquiry this call belongs to, or the way to make one. */
function EnquiryPanel({ data }: { data: VoiceCallDetail }) {
  const createEnquiry = useCreateEnquiryFromCall();
  const enquiry = data.enquiry;
  if (enquiry) {
    const checkIn = (enquiry.preferredCheckIn || '').slice(0, 10);
    const checkOut = (enquiry.preferredCheckOut || '').slice(0, 10);
    const stay = stayLength(checkIn, checkOut);
    const adults = enquiry.adults ?? 0;
    const people = adults || enquiry.children
      ? `${adults} adult${adults === 1 ? '' : 's'}${enquiry.children ? `, ${enquiry.children} child${enquiry.children === 1 ? '' : 'ren'}` : ''}`
      : '';
    return (
      <div className="space-y-3 rounded-lg border border-line bg-tint p-3 sm:p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div className="flex min-w-0 flex-wrap items-center gap-2">
            <span className="text-xs font-medium uppercase tracking-wide text-muted">Enquiry</span>
            {enquiry.status && <Badge className={getStatusColor(enquiry.status)}>{labelOf(ENQUIRY_STATUSES, enquiry.status)}</Badge>}
            {enquiry.enquiryType && <Badge className="bg-status-neutral text-status-neutral-fg">{labelOf(ENQUIRY_TYPES, enquiry.enquiryType)}</Badge>}
          </div>
          <Button type="button" size="sm" onClick={() => navigate(`/enquiries/${enquiry.id}`)}>Open enquiry</Button>
        </div>
        <div className="flex flex-wrap gap-2">
          {checkIn ? (
            <Fact icon={CalendarDays}>
              {day(checkIn)}
              {checkOut && checkOut !== checkIn ? ` → ${day(checkOut)}` : ''}
              {stay && !stay.warn ? ` · ${stay.text}` : ''}
            </Fact>
          ) : <Fact icon={CalendarDays}>No dates yet</Fact>}
          {people && <Fact icon={Users}>{people}</Fact>}
          {enquiry.foodPreference && <Fact icon={UtensilsCrossed}>{enquiry.foodPreference}</Fact>}
        </div>
      </div>
    );
  }

  const saves = (data.actions || []).filter((a) => a.what === 'Saved the enquiry');
  const lastSave = saves[saves.length - 1];
  const held = lastSave?.outcome?.status === 'held';
  const failed = lastSave?.outcome?.status === 'failed';
  const message = lastSave
    ? held
      ? 'The assistant collected the details, but the save never went through because the caller had not confirmed them. Create the enquiry from what it heard, check it, then call the guest back.'
      : failed
        ? 'The assistant tried to save the enquiry, but it failed. Create the enquiry from what it heard, check it, then call the guest back.'
        : 'The assistant collected the details but no enquiry has arrived from Zoft. Create it from what the assistant heard, check it, then call the guest back.'
    : 'The assistant did not save an enquiry. Create one from this call so it shows up in the follow-up list.';

  return (
    <div className="space-y-3 rounded-lg border border-amber-300 bg-amber-50 p-3 sm:p-4 dark:border-amber-700 dark:bg-amber-950/40">
      <div className="flex gap-2">
        <CircleAlert className="mt-0.5 h-4 w-4 shrink-0 text-amber-700 dark:text-amber-300" aria-hidden />
        <div className="space-y-1">
          <p className="text-sm font-semibold text-ink">No enquiry on this call yet</p>
          <p className="text-sm text-ink">{message}</p>
        </div>
      </div>
      <Button
        type="button"
        className="w-full sm:w-auto"
        disabled={createEnquiry.isPending}
        onClick={() => createEnquiry.mutate(data.id, {
          onSuccess: (res) => {
            toast.success(res.prefilled ? 'Enquiry created from what the assistant heard. Check the details.' : 'Enquiry created. Fill in the details.');
            navigate(`/enquiries/${res.enquiryId}`);
          },
          onError: (err) => toast.error(errorMessage(err, 'Could not create the enquiry')),
        })}
      >
        Create enquiry from this call
      </Button>
    </div>
  );
}

/** The name the assistant heard, from its latest tool call that carried one. */
function heardName(actions: CallAction[]) {
  for (let i = actions.length - 1; i >= 0; i -= 1) {
    const d = actions[i].details;
    if (d && typeof d === 'object' && !Array.isArray(d)) {
      const name = (d as Record<string, unknown>).name;
      if (typeof name === 'string' && name.trim()) return name.trim();
    }
  }
  return '';
}

function Header({ data }: { data: VoiceCallDetail }) {
  const heard = heardName(data.actions || []);
  const known = data.enquiry?.callerName || data.guest?.name || data.customerName;
  const who = known || heard || 'Unknown caller';
  const customer = data.customerNumber || data.enquiry?.phone || '';
  const digits = customer.replace(/\D/g, '');
  const DirIcon = DIRECTION_ICON[data.direction] || Phone;
  const when = [data.startedAt ? formatDateTime(data.startedAt) : '', formatDuration(data.durationSec)].filter(Boolean).join(' · ');

  return (
    <Card className="space-y-4 p-4 sm:p-6">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-2">
          <Button type="button" variant="ghost" size="sm" className="-ml-3 text-muted" onClick={() => navigate('/calls')}>
            <ArrowLeft className="h-4 w-4" /> AI calls
          </Button>
          <h1 className="truncate text-xl font-semibold text-ink sm:text-2xl">{who}</h1>
          {!known && heard && <p className="text-xs text-muted">Name as the assistant heard it</p>}
          {when && <p className="text-sm text-muted">{when}</p>}
          <div className="flex flex-wrap items-center gap-2">
            <Badge className="bg-status-neutral text-status-neutral-fg">
              <DirIcon className="mr-1 h-3 w-3" aria-hidden />
              {DIRECTION_LABEL[data.direction] || data.direction}
            </Badge>
            {data.handledBy === 'ai' && (
              <Badge className="bg-status-neutral text-status-neutral-fg"><Bot className="mr-1 h-3 w-3" aria-hidden /> AI assistant</Badge>
            )}
            {data.callbackCount > 0 && (
              <Badge className="bg-status-neutral text-status-neutral-fg">
                {data.callbackCount} staff call-back{data.callbackCount === 1 ? '' : 's'}
              </Badge>
            )}
            {data.recordingState !== 'STORED' && (
              <Badge className={data.recordingState === 'FAILED' ? OUTCOME.failed.badge : 'bg-status-neutral text-status-neutral-fg'}>
                {RECORDING_LABEL[data.recordingState] || 'No recording'}
              </Badge>
            )}
          </div>
        </div>
        {digits && (
          <Button asChild variant="outline">
            <a href={`tel:+${digits}`}><Phone className="h-4 w-4" /> Call back</a>
          </Button>
        )}
      </div>

      <div className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
        {digits ? (
          <span className="inline-flex items-center gap-1">
            <a href={`tel:+${digits}`} className="font-medium text-ink hover:underline">{displayPhone(customer)}</a>
            <CopyButton text={`+${digits}`} label="Copy phone number" />
          </span>
        ) : <span className="text-muted">Caller's number not shared</span>}
        {data.guest && (
          <button type="button" className="inline-flex items-center gap-1 text-muted hover:text-ink hover:underline" onClick={() => navigate(`/guests/${data.guest!.id}`)}>
            <UserRound className="h-3.5 w-3.5" aria-hidden /> Guest profile: {data.guest.name}
          </button>
        )}
      </div>

      <EnquiryPanel data={data} />
    </Card>
  );
}

function Legs({ data }: { data: VoiceCallDetail }) {
  const [open, setOpen] = useState<string | null>(null);
  const legs = data.legs || [];
  return (
    <Card className="space-y-4 p-4 sm:p-6">
      <SectionTitle>Staff call-backs</SectionTitle>
      {legs.map((leg) => (
        <div key={leg.id} className="space-y-3 rounded-lg border border-line p-3 sm:p-4">
          <div className="flex flex-wrap items-center gap-2">
            <p className="text-sm font-medium text-ink">{leg.staffName || 'Staff'}</p>
            {leg.status && <Badge className="bg-status-neutral text-status-neutral-fg">{leg.status}</Badge>}
            <span className="text-xs text-muted">
              {[leg.startedAt ? formatDateTime(leg.startedAt) : '', formatDuration(leg.durationSec)].filter(Boolean).join(' · ')}
            </span>
          </div>
          {(leg.summary || leg.shortSummary) && <p className="text-sm leading-relaxed text-ink">{leg.summary || leg.shortSummary}</p>}
          <CallRecording callId={data.id} state={leg.recordingState} path={`/calls/${data.id}/legs/${leg.id}/recording`} label="callback" />
          {leg.turns.length > 0 && (
            <>
              <button
                type="button"
                className="inline-flex items-center gap-1 text-xs text-muted hover:text-ink"
                aria-expanded={open === leg.id}
                onClick={() => setOpen(open === leg.id ? null : leg.id)}
              >
                <ChevronDown className={cn('h-3.5 w-3.5 transition-transform', open === leg.id && 'rotate-180')} aria-hidden />
                {open === leg.id ? 'Hide transcript' : 'Show transcript'}
              </button>
              {open === leg.id && <Transcript turns={leg.turns} />}
            </>
          )}
        </div>
      ))}
    </Card>
  );
}

function CallFacts({ data, isAdmin }: { data: VoiceCallDetail; isAdmin: boolean }) {
  const [tech, setTech] = useState(false);
  return (
    <Card className="space-y-2 p-4 sm:p-5">
      <SectionTitle>Call details</SectionTitle>
      <dl className="divide-y divide-line">
        <Row label="Direction">{DIRECTION_LABEL[data.direction] || data.direction}</Row>
        <Row label="Caller">{displayPhone(data.customerNumber || '') || 'Not shared by Zoft'}</Row>
        {data.businessNumber && <Row label="Resort number">{displayPhone(data.businessNumber)}</Row>}
        <Row label="Length">{formatDuration(data.durationSec) || 'Not known'}{data.billedSec ? ` (billed ${formatDuration(data.billedSec)})` : ''}</Row>
        {data.carrierStatus && <Row label="Phone line">{data.carrierStatus}</Row>}
        {data.aiStatus && <Row label="AI call status">{data.aiStatus}</Row>}
        {data.handledBy && <Row label="Handled by">{data.handledBy === 'ai' ? 'AI assistant' : data.handledBy}</Row>}
        {data.telephonyProvider && <Row label="Provider">{sentence(data.telephonyProvider.toLowerCase())}</Row>}
        <Row label="Copied to CRM">{data.syncedAt ? formatDateTime(data.syncedAt) : 'Not known'}</Row>
      </dl>
      {isAdmin && (
        <>
          <button
            type="button"
            className="inline-flex items-center gap-1 pt-1 text-xs text-muted hover:text-ink"
            aria-expanded={tech}
            onClick={() => setTech((v) => !v)}
          >
            <ChevronDown className={cn('h-3.5 w-3.5 transition-transform', tech && 'rotate-180')} aria-hidden />
            {tech ? 'Hide technical details' : 'Technical details'}
          </button>
          {tech && (
            <dl className="divide-y divide-line rounded-md border border-line bg-tint px-3">
              <Row label="Zoft assistant" mono>{data.agentId || 'Unknown'}</Row>
              <Row label="Instructions version" mono>{data.agentVersionId || 'Unknown'}</Row>
              <Row label="Zoft call id" mono>{data.zoftCallId}</Row>
              {data.ultravoxCallId && <Row label="AI call id" mono>{data.ultravoxCallId}</Row>}
              {data.twilioCallSid && <Row label="Phone call id" mono>{data.twilioCallSid}</Row>}
              {data.zoftUpdatedAt && <Row label="Changed in Zoft">{formatDateTime(data.zoftUpdatedAt)}</Row>}
            </dl>
          )}
        </>
      )}
    </Card>
  );
}

function AuditCard({ callId }: { callId: string }) {
  const audit = useCallAudit(callId, true);
  const rows = audit.data || [];
  return (
    <Card className="space-y-3 p-4 sm:p-5">
      <SectionTitle>Who opened this call</SectionTitle>
      {rows.length === 0 ? <p className="text-sm text-muted">Nobody yet.</p> : (
        <ul className="max-h-72 space-y-2 overflow-y-auto pr-1 text-sm">
          {rows.map((row, i) => (
            <li key={i} className="flex flex-col">
              <span className="text-ink">
                {row.user} <span className="text-muted">· {ACTION_LABEL[row.action] || row.action}{row.detail && row.action !== 'VIEW' && row.action !== 'PLAY' ? `: ${row.detail}` : ''}</span>
              </span>
              <span className="text-xs text-muted">{row.at ? formatDateTime(row.at) : ''}</span>
            </li>
          ))}
        </ul>
      )}
    </Card>
  );
}

export default function CallDetailPage({ callId }: { callId: string }) {
  const isAdmin = useAuthStore((s) => s.user?.role === 'ADMIN');
  const { data, isLoading, isError, refetch } = useCall(callId);
  const [showRecord, setShowRecord] = useState(false);

  if (isError) return <div className="p-6"><ErrorState message="Call not found." onRetry={() => refetch()} /></div>;
  if (isLoading || !data) {
    return (
      <div className="mx-auto max-w-6xl space-y-4 p-4 sm:p-6">
        <Skeleton className="h-48" />
        <div className="grid gap-4 lg:grid-cols-3"><Skeleton className="h-96 lg:col-span-2" /><Skeleton className="h-96" /></div>
      </div>
    );
  }

  const summary = data.summary || data.shortSummary;
  const actions = data.actions || [];
  const turns = data.turns || [];
  const transcriptText = turns.map((t) => `${t.who === 'agent' ? 'Assistant' : t.who === 'guest' ? 'Guest' : t.who === 'staff' ? 'Staff' : '—'}: ${t.text}`).join('\n');

  // On phones the two columns fold into one list (display: contents), ordered so the next step comes
  // first and the long transcript after it; from lg up they are two real columns.
  return (
    <div className="mx-auto max-w-6xl space-y-4 p-4 sm:p-6">
      <Header data={data} />
      <div className="flex flex-col gap-4 lg:grid lg:grid-cols-3 lg:items-start">
        <div className="contents lg:col-span-2 lg:block lg:space-y-4">
          <Card className="order-1 space-y-4 p-4 sm:p-6">
            <SectionTitle aside={data.sentiment ? <Badge className="bg-status-neutral text-status-neutral-fg">Mood: {sentence(data.sentiment)}</Badge> : null}>
              Summary
            </SectionTitle>
            {summary
              ? <p className="whitespace-pre-wrap text-sm leading-relaxed text-ink">{summary}</p>
              : <p className="text-sm text-muted">Zoft has no summary for this call.</p>}
            <div className="space-y-2 border-t border-line pt-4">
              <h3 className="text-sm font-medium text-ink">Recording</h3>
              <CallRecording callId={data.id} state={data.recordingState} />
            </div>
          </Card>
          <Card className="order-3 space-y-3 p-4 sm:p-6">
            <SectionTitle aside={turns.length ? <CopyButton text={transcriptText} label="Copy transcript" /> : null}>
              Transcript
            </SectionTitle>
            <div className="lg:max-h-[70vh] lg:overflow-y-auto lg:pr-2">
              <Transcript turns={turns} />
            </div>
          </Card>
          {(data.legs || []).length > 0 && <div className="order-4"><Legs data={data} /></div>}
        </div>
        <div className="contents lg:block lg:space-y-4">
          {actions.length > 0 && <div className="order-2"><AiActions actions={actions} /></div>}
          <div className="order-5"><CallFacts data={data} isAdmin={isAdmin} /></div>
          {isAdmin && <div className="order-6"><AuditCard callId={data.id} /></div>}
          {isAdmin && data.zoftRecord && (
            <Card className="order-7 space-y-2 p-4 sm:p-5">
              <SectionTitle aside={<Button type="button" size="sm" variant="outline" onClick={() => setShowRecord((v) => !v)}>{showRecord ? 'Hide' : 'Show'}</Button>}>
                Zoft's record
              </SectionTitle>
              <p className="text-sm text-muted">The call as Zoft stored it, for audits. Internal costs and short-lived links are left out.</p>
              {showRecord && <pre className="max-h-96 overflow-auto rounded-md bg-tint p-3 text-xs text-ink">{JSON.stringify(data.zoftRecord, null, 2)}</pre>}
            </Card>
          )}
        </div>
      </div>
    </div>
  );
}
