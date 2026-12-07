import { useEffect, useRef, useState } from 'react';
import { ChevronDown, Maximize2, Mic, Plus, Square, Upload } from 'lucide-react';
import { toast } from 'sonner';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { PhoneField } from '@/components/phone-field';
import { Textarea } from '@/components/ui/textarea';
import { useEnquiryLookup, type Enquiry } from '@/hooks/useEnquiries';
import { navigate } from '@/lib/navigate';
import { useAuthStore } from '@/stores/auth.store';
import { errorMessage } from '@/lib/errors';
import { cn, getStatusColor } from '@/lib/utils';

export const ENQUIRY_TYPES = [
  ['ROOM_STAY', 'Room stay'],
  ['DAY_OUTING', 'Day outing'],
  ['EVENT', 'Event/Function'],
  ['RESTAURANT', 'Restaurant'],
  ['ACTIVITY', 'Activity'],
  ['OTHER', 'Other'],
] as const;

export const ENQUIRY_SOURCES = [
  ['PHONE', 'Phone'],
  ['WHATSAPP', 'WhatsApp'],
  ['WALK_IN', 'Walk-in'],
  ['INSTAGRAM', 'Instagram'],
  ['REFERRAL', 'Referral'],
  ['OTHER', 'Other'],
  ['AI_CALL', 'AI assistant call'],
  ['AI_CHAT', 'AI assistant chat'],
] as const;

export const ENQUIRY_STATUSES = [
  ['NEW', 'New'],
  ['FOLLOW_UP', 'Follow-up'],
  ['QUOTED', 'Quoted'],
  ['CONVERTED', 'Converted to booking'],
  ['LOST', 'Lost'],
] as const;

export function labelOf(options: readonly (readonly [string, string])[], value?: string | null) {
  return options.find(([key]) => key === value)?.[1] || value || '';
}

export interface EnquiryFormValue {
  callerName: string;
  phone: string;
  alternatePhone: string;
  email: string;
  enquiryType: string;
  source: string;
  preferredCheckIn: string;
  preferredCheckOut: string;
  adults: string;
  children: string;
  interest: string;
  foodPreference: string;
  budget: string;
  heardAbout: string;
  callDirection: string;
  callAt: string;
  durationMinutes: string;
  status: string;
  nextFollowUpAt: string;
  notes: string;
}

export function emptyEnquiryForm(): EnquiryFormValue {
  const now = new Date();
  const local = new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  return {
    callerName: '',
    phone: '',
    alternatePhone: '',
    email: '',
    enquiryType: 'ROOM_STAY',
    source: 'PHONE',
    preferredCheckIn: '',
    preferredCheckOut: '',
    adults: '2',
    children: '0',
    interest: '',
    foodPreference: '',
    budget: '',
    heardAbout: '',
    callDirection: 'INCOMING',
    callAt: local,
    durationMinutes: '',
    status: 'NEW',
    nextFollowUpAt: '',
    notes: '',
  };
}

export function enquiryToForm(row: Enquiry): EnquiryFormValue {
  const date = (value?: string | null) => (value ? value.slice(0, 10) : '');
  const local = (value?: string | null) => {
    if (!value) return '';
    const parsed = new Date(value);
    if (Number.isNaN(parsed.getTime())) return value.slice(0, 16);
    return new Date(parsed.getTime() - parsed.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
  };
  return {
    callerName: row.callerName || '',
    phone: row.phone || '',
    alternatePhone: row.alternatePhone || '',
    email: row.email || '',
    enquiryType: row.enquiryType || 'ROOM_STAY',
    source: row.source || 'PHONE',
    preferredCheckIn: date(row.preferredCheckIn),
    preferredCheckOut: date(row.preferredCheckOut),
    adults: String(row.adults ?? 1),
    children: String(row.children ?? 0),
    interest: row.interest || '',
    foodPreference: row.foodPreference || '',
    budget: row.budget != null ? String(row.budget) : '',
    heardAbout: row.heardAbout || '',
    callDirection: row.callDirection || 'INCOMING',
    callAt: local(row.callAt),
    durationMinutes: row.durationSeconds != null ? String(Math.round(row.durationSeconds / 60)) : '',
    status: row.status || 'NEW',
    nextFollowUpAt: date(row.nextFollowUpAt),
    notes: row.notes || '',
  };
}

export function formToBody(form: EnquiryFormValue) {
  return {
    callerName: form.callerName.trim(),
    phone: form.phone,
    alternatePhone: form.alternatePhone || null,
    email: form.email.trim() || null,
    enquiryType: form.enquiryType,
    source: form.source,
    preferredCheckIn: form.preferredCheckIn || null,
    preferredCheckOut: form.preferredCheckOut || null,
    adults: Number(form.adults || 0),
    children: Number(form.children || 0),
    interest: form.interest || null,
    foodPreference: form.foodPreference.trim() || null,
    budget: form.budget ? Number(form.budget) : null,
    heardAbout: form.heardAbout || null,
    callDirection: form.callDirection,
    callAt: form.callAt ? new Date(form.callAt).toISOString() : null,
    durationSeconds: form.durationMinutes ? Math.round(Number(form.durationMinutes) * 60) : null,
    status: form.status,
    nextFollowUpAt: form.nextFollowUpAt || null,
    notes: form.notes,
  };
}

function NotesField({
  draftKey,
  value,
  onChange,
}: {
  draftKey: string;
  value: string;
  onChange: (value: string) => void;
}) {
  const ref = useRef<HTMLTextAreaElement>(null);
  const [open, setOpen] = useState(false);
  const grow = (node: HTMLTextAreaElement | null) => {
    if (!node) return;
    node.style.height = 'auto';
    node.style.height = `${Math.max(node.scrollHeight, 72)}px`;
  };

  useEffect(() => {
    grow(ref.current);
  }, [value]);

  useEffect(() => {
    const handle = window.setTimeout(() => {
      localStorage.setItem(draftKey, value);
    }, 400);
    return () => window.clearTimeout(handle);
  }, [draftKey, value]);

  return (
    <div className="space-y-1">
      <div className="flex items-center justify-between gap-2">
        <Label htmlFor="enquiry-notes">Notes</Label>
        <Button type="button" size="sm" variant="outline" onClick={() => setOpen(true)} aria-label="Expand notes">
          <Maximize2 className="h-4 w-4" /> Expand
        </Button>
      </div>
      <Textarea
        id="enquiry-notes"
        ref={ref}
        rows={3}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        className="min-h-[4.5rem] resize-y"
      />
      <p className="text-xs text-muted">{value.length} characters</p>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-h-[90vh] max-w-3xl">
          <DialogHeader>
            <DialogTitle>Notes</DialogTitle>
          </DialogHeader>
          <Textarea rows={16} value={value} onChange={(e) => onChange(e.target.value)} className="min-h-[50vh]" />
          <p className="text-xs text-muted">{value.length} characters</p>
        </DialogContent>
      </Dialog>
    </div>
  );
}

const SELECT_CLASS = 'w-full rounded-md border border-line bg-surface px-3 py-2 text-sm text-ink';

function Section({ title, hint, children, first }: { title: string; hint?: string; children: React.ReactNode; first?: boolean }) {
  return (
    <section className={cn('space-y-4', !first && 'border-t border-line pt-6')}>
      <div>
        <h2 className="text-sm font-semibold text-ink">{title}</h2>
        {hint && <p className="mt-0.5 text-xs text-muted">{hint}</p>}
      </div>
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">{children}</div>
    </section>
  );
}

function localDate(offsetDays: number) {
  const d = new Date();
  d.setDate(d.getDate() + offsetDays);
  return new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}

/** "2 nights", "Same-day visit", or a warning when the dates are the wrong way round. */
export function stayLength(checkIn: string, checkOut: string): { text: string; warn: boolean } | null {
  if (!checkIn || !checkOut) return null;
  const nights = Math.round((Date.parse(checkOut) - Date.parse(checkIn)) / 86_400_000);
  if (Number.isNaN(nights)) return null;
  if (nights < 0) return { text: 'Check-out is before check-in', warn: true };
  if (nights === 0) return { text: 'Same-day visit', warn: false };
  return { text: `${nights} night${nights === 1 ? '' : 's'}`, warn: false };
}

const FOLLOW_UP_CHIPS: [string, number][] = [['Today', 0], ['Tomorrow', 1], ['In 3 days', 3], ['Next week', 7]];

export function EnquiryForm({
  draftKey,
  value,
  onChange,
  staffName,
  excludeEnquiryId,
  callDetailsOpen = true,
}: {
  draftKey: string;
  value: EnquiryFormValue;
  onChange: (next: EnquiryFormValue) => void;
  staffName: string;
  excludeEnquiryId?: string;
  /** New enquiries start with the call details open; saved ones keep them folded away. */
  callDetailsOpen?: boolean;
}) {
  const isAdmin = useAuthStore((s) => s.user?.role) === 'ADMIN';
  const { data: matches } = useEnquiryLookup(value.phone);
  const set = (patch: Partial<EnquiryFormValue>) => onChange({ ...value, ...patch });
  const others = (matches || []).filter((row) => !(row.type === 'enquiry' && row.id === excludeEnquiryId));
  const [showAlt, setShowAlt] = useState(Boolean(value.alternatePhone));
  const stay = stayLength(value.preferredCheckIn, value.preferredCheckOut);

  return (
    <div className="space-y-6">
      <Section title="Guest" hint="Who to call back." first>
        <div className="space-y-1">
          <Label htmlFor="caller-name">Name</Label>
          <Input id="caller-name" value={value.callerName} onChange={(e) => set({ callerName: e.target.value })} />
        </div>
        <div className="space-y-1">
          <Label htmlFor="enquiry-email">Email</Label>
          <Input id="enquiry-email" type="email" placeholder="Optional" value={value.email} onChange={(e) => set({ email: e.target.value })} />
        </div>
        <div className="space-y-1 sm:col-span-2">
          <Label>Phone</Label>
          <PhoneField value={value.phone} onChange={(phone) => set({ phone })} />
          {others.length > 0 && (
            <div className="rounded-md border border-line bg-tint px-3 py-2 text-sm text-ink" role="status">
              This number is already on file.
              <ul className="mt-1 space-y-1">
                {others.map((row) => (
                  <li key={`${row.type}-${row.id}`}>
                    {row.type === 'lead' && !isAdmin ? (
                      <span>Lead: {row.name}</span>
                    ) : (
                      <button
                        type="button"
                        className="text-accent underline"
                        onClick={() => navigate(row.type === 'guest' ? `/guests/${row.id}` : row.type === 'enquiry' ? `/enquiries/${row.id}` : '/leads')}
                      >
                        {row.type === 'guest' ? 'Guest' : row.type === 'enquiry' ? 'Enquiry' : 'Lead'}: {row.name}
                      </button>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {!showAlt && (
            <button type="button" className="inline-flex items-center gap-1 pt-1 text-xs text-accent hover:underline" onClick={() => setShowAlt(true)}>
              <Plus className="h-3 w-3" /> Add alternate phone
            </button>
          )}
        </div>
        {showAlt && (
          <div className="space-y-1 sm:col-span-2">
            <Label>Alternate phone</Label>
            <PhoneField value={value.alternatePhone} onChange={(alternatePhone) => set({ alternatePhone })} />
          </div>
        )}
      </Section>

      <Section title="What they want" hint="Dates, people and food, as the guest asked.">
        <div className="space-y-1">
          <Label htmlFor="enquiry-type">Enquiry type</Label>
          <select id="enquiry-type" className={SELECT_CLASS} value={value.enquiryType} onChange={(e) => set({ enquiryType: e.target.value })}>
            {ENQUIRY_TYPES.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
        </div>
        <div className="space-y-1">
          <Label htmlFor="enquiry-source">Source</Label>
          <select id="enquiry-source" className={SELECT_CLASS} value={value.source} onChange={(e) => set({ source: e.target.value })}>
            {ENQUIRY_SOURCES.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
          </select>
        </div>
        <div className="space-y-1">
          <Label htmlFor="pref-in">Check-in</Label>
          <Input id="pref-in" type="date" value={value.preferredCheckIn} onChange={(e) => set({ preferredCheckIn: e.target.value })} />
        </div>
        <div className="space-y-1">
          <Label htmlFor="pref-out">Check-out</Label>
          <Input id="pref-out" type="date" min={value.preferredCheckIn || undefined} value={value.preferredCheckOut} onChange={(e) => set({ preferredCheckOut: e.target.value })} />
          {stay && <p className={cn('text-xs', stay.warn ? 'text-red-600 dark:text-red-400' : 'text-muted')}>{stay.text}</p>}
        </div>
        <div className="space-y-1">
          <Label htmlFor="adults">Adults</Label>
          <Input id="adults" type="number" min={0} value={value.adults} onChange={(e) => set({ adults: e.target.value })} />
        </div>
        <div className="space-y-1">
          <Label htmlFor="children">Children</Label>
          <Input id="children" type="number" min={0} value={value.children} onChange={(e) => set({ children: e.target.value })} />
        </div>
        <div className="space-y-1 sm:col-span-2">
          <Label htmlFor="food">Food preference</Label>
          <Input id="food" placeholder="Veg, non-veg, Jain, a mix, allergies" value={value.foodPreference} onChange={(e) => set({ foodPreference: e.target.value })} />
        </div>
        <div className="space-y-1">
          <Label htmlFor="interest">Room or package</Label>
          <Input id="interest" placeholder="Optional" value={value.interest} onChange={(e) => set({ interest: e.target.value })} />
        </div>
        <div className="space-y-1">
          <Label htmlFor="budget">Budget (INR)</Label>
          <Input id="budget" type="number" min={0} placeholder="Optional" value={value.budget} onChange={(e) => set({ budget: e.target.value })} />
        </div>
      </Section>

      <Section title="Follow-up" hint="Where this enquiry stands and when to call next.">
        <div className="space-y-2 sm:col-span-2">
          <Label id="status-label">Status</Label>
          <div role="radiogroup" aria-labelledby="status-label" className="flex flex-wrap gap-2">
            {ENQUIRY_STATUSES.map(([key, label]) => {
              const on = value.status === key;
              return (
                <button
                  key={key}
                  type="button"
                  role="radio"
                  aria-checked={on}
                  onClick={() => set({ status: key })}
                  className={cn(
                    'rounded-full border px-3 py-1.5 text-sm transition-colors',
                    on ? cn(getStatusColor(key), 'border-transparent font-medium') : 'border-line bg-surface text-muted hover:text-ink',
                  )}
                >
                  {label}
                </button>
              );
            })}
          </div>
        </div>
        <div className="space-y-2 sm:col-span-2">
          <Label htmlFor="follow">Next follow-up</Label>
          <div className="flex flex-wrap items-center gap-2">
            <Input id="follow" type="date" className="w-[170px]" value={value.nextFollowUpAt} onChange={(e) => set({ nextFollowUpAt: e.target.value })} />
            {FOLLOW_UP_CHIPS.map(([label, days]) => {
              const day = localDate(days);
              return (
                <button
                  key={label}
                  type="button"
                  onClick={() => set({ nextFollowUpAt: day })}
                  className={cn(
                    'rounded-full border px-3 py-1 text-xs',
                    value.nextFollowUpAt === day ? 'border-accent text-accent' : 'border-line text-muted hover:text-ink',
                  )}
                >
                  {label}
                </button>
              );
            })}
            {value.nextFollowUpAt && (
              <button type="button" className="text-xs text-muted underline hover:text-ink" onClick={() => set({ nextFollowUpAt: '' })}>Clear</button>
            )}
          </div>
        </div>
        <div className="sm:col-span-2">
          <NotesField draftKey={draftKey} value={value.notes} onChange={(notes) => set({ notes })} />
        </div>
      </Section>

      <details className="group border-t border-line pt-6" open={callDetailsOpen}>
        <summary className="flex cursor-pointer list-none items-center justify-between gap-2 [&::-webkit-details-marker]:hidden">
          <span>
            <span className="block text-sm font-semibold text-ink">Call details</span>
            <span className="mt-0.5 block text-xs text-muted">Direction, time, length, who took it and how they found us.</span>
          </span>
          <ChevronDown className="h-4 w-4 text-muted transition-transform group-open:rotate-180" aria-hidden />
        </summary>
        <div className="mt-4 grid grid-cols-1 gap-4 sm:grid-cols-2">
          <div className="space-y-1">
            <Label htmlFor="direction">Call direction</Label>
            <select id="direction" className={SELECT_CLASS} value={value.callDirection} onChange={(e) => set({ callDirection: e.target.value })}>
              <option value="INCOMING">Incoming</option>
              <option value="OUTGOING">Outgoing</option>
            </select>
          </div>
          <div className="space-y-1">
            <Label htmlFor="call-at">Call date and time</Label>
            <Input id="call-at" type="datetime-local" value={value.callAt} onChange={(e) => set({ callAt: e.target.value })} />
          </div>
          <div className="space-y-1">
            <Label htmlFor="duration">Call duration (minutes)</Label>
            <Input id="duration" type="number" min={0} value={value.durationMinutes} onChange={(e) => set({ durationMinutes: e.target.value })} />
          </div>
          <div className="space-y-1">
            <Label htmlFor="staff">Taken by</Label>
            <Input id="staff" value={staffName} readOnly />
          </div>
          <div className="space-y-1 sm:col-span-2">
            <Label htmlFor="heard">How they heard about us</Label>
            <Input id="heard" placeholder="Optional" value={value.heardAbout} onChange={(e) => set({ heardAbout: e.target.value })} />
          </div>
        </div>
      </details>
    </div>
  );
}

export function RecordingUploader({
  onFile,
  busy,
  progress,
}: {
  onFile: (file: File) => void;
  busy?: boolean;
  progress?: number;
}) {
  const [recording, setRecording] = useState(false);
  const recorder = useRef<MediaRecorder | null>(null);
  const chunks = useRef<Blob[]>([]);

  const take = (file: File) => {
    const ok = ['audio/mpeg', 'audio/mp4', 'audio/wav', 'audio/ogg', 'audio/webm', 'video/webm', ''];
    const name = file.name.toLowerCase();
    const extOk = ['.mp3', '.m4a', '.wav', '.ogg', '.webm'].some((ext) => name.endsWith(ext));
    if (!extOk && file.type && !ok.includes(file.type) && !file.type.startsWith('audio/')) {
      toast.error('Choose an mp3, m4a, wav, ogg, or webm file');
      return;
    }
    if (file.size > 25 * 1024 * 1024) {
      toast.error('Recording is over 25 MB');
      return;
    }
    onFile(file);
  };

  const toggleMic = async () => {
    if (recording && recorder.current) {
      recorder.current.stop();
      setRecording(false);
      return;
    }
    if (!navigator.mediaDevices?.getUserMedia || typeof MediaRecorder === 'undefined') {
      toast.error('This browser cannot record audio');
      return;
    }
    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      const media = new MediaRecorder(stream);
      chunks.current = [];
      media.ondataavailable = (event) => {
        if (event.data.size) chunks.current.push(event.data);
      };
      media.onstop = () => {
        stream.getTracks().forEach((track) => track.stop());
        const type = media.mimeType || 'audio/webm';
        const blob = new Blob(chunks.current, { type });
        take(new File([blob], 'call.webm', { type }));
      };
      recorder.current = media;
      media.start();
      setRecording(true);
    } catch (err) {
      toast.error(errorMessage(err, 'Microphone permission was blocked'));
    }
  };

  return (
    <div className="space-y-3">
      <div
        className="rounded-lg border border-dashed border-line bg-surface px-4 py-6 text-center"
        onDragOver={(e) => e.preventDefault()}
        onDrop={(e) => {
          e.preventDefault();
          const file = e.dataTransfer.files?.[0];
          if (file) take(file);
        }}
      >
        <Upload className="mx-auto h-5 w-5 text-muted" />
        <p className="mt-2 text-sm text-ink">Drop a call recording here, or choose a file.</p>
        <p className="text-xs text-muted">mp3, m4a, wav, ogg, webm. Up to 25 MB.</p>
        <label className="mt-3 inline-block">
          <input
            type="file"
            accept="audio/*,.mp3,.m4a,.wav,.ogg,.webm"
            className="sr-only"
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) take(file);
              e.target.value = '';
            }}
          />
          <span className="inline-flex cursor-pointer rounded-md border border-line bg-surface px-3 py-2 text-sm text-ink">Choose file</span>
        </label>
      </div>
      <Button type="button" variant="outline" onClick={toggleMic} aria-pressed={recording}>
        {recording ? <Square className="h-4 w-4" /> : <Mic className="h-4 w-4" />}
        {recording ? 'Stop recording' : 'Record from microphone'}
      </Button>
      {busy && (
        <div className="h-2 overflow-hidden rounded-full bg-line" aria-valuenow={progress || 0} aria-valuemin={0} aria-valuemax={100} role="progressbar">
          <div className="h-full bg-accent" style={{ width: `${progress || 0}%` }} />
        </div>
      )}
    </div>
  );
}
