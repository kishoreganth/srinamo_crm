import { useEffect, useState } from 'react';
import { Bot, Download, Headset, Loader2, User } from 'lucide-react';
import { Button } from '@/components/ui/button';
import api from '@/lib/api';
import { cn } from '@/lib/utils';

export function formatDuration(sec?: number | null) {
  if (sec == null) return '';
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return m ? `${m} min ${s.toString().padStart(2, '0')} s` : `${s} s`;
}

export const DIRECTION_LABEL: Record<string, string> = {
  inbound: 'Incoming',
  outbound: 'Outgoing',
  playground: 'Test call',
};

export const RECORDING_LABEL: Record<string, string> = {
  PENDING: 'Waiting for Zoft',
  STORED: 'Recording',
  NONE: 'No recording',
  FAILED: 'Copy failed',
};

/**
 * Plays a call recording. The file needs the login token, so it is fetched as a blob only when
 * the user presses Load (each load is one PLAY row in the audit log).
 */
export function CallRecording({ callId, state, path, label = 'call' }: { callId: string; state: string; path?: string; label?: string }) {
  const [src, setSrc] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => () => { if (src) URL.revokeObjectURL(src); }, [src]);

  if (state !== 'STORED') {
    return <p className="text-sm text-muted">{state === 'PENDING' ? 'The recording is still being copied from Zoft. Check back in a few minutes.' : RECORDING_LABEL[state] || 'No recording'}</p>;
  }
  const load = async () => {
    setBusy(true);
    setError('');
    try {
      const res = await api.get(path || `/calls/${callId}/recording`, { responseType: 'blob' });
      setSrc(URL.createObjectURL(res.data));
    } catch {
      setError('Could not load the recording.');
    } finally {
      setBusy(false);
    }
  };
  if (!src) {
    return (
      <div className="space-y-1">
        <Button type="button" variant="outline" size="sm" onClick={load} disabled={busy}>
          {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : null} Load recording
        </Button>
        {error && <p className="text-sm text-red-600 dark:text-red-400">{error}</p>}
        <p className="text-xs text-muted">Playing a recording is logged.</p>
      </div>
    );
  }
  return (
    <div className="flex flex-wrap items-center gap-2">
      <audio controls autoPlay={false} src={src} className="w-full max-w-xl" aria-label="Call recording" />
      <a href={src} download={`${label}-${callId}.mp3`} className="inline-flex items-center gap-1 text-sm text-ink underline">
        <Download className="h-4 w-4" /> Save
      </a>
    </div>
  );
}

export interface TranscriptTurn {
  who: 'agent' | 'guest' | 'staff' | 'note';
  text: string;
}

/** Turns come from the API already cleaned (system cues and tool guidance removed). */
export function Transcript({ turns }: { turns?: TranscriptTurn[] | null }) {
  if (!turns || !turns.length) return <p className="text-sm text-muted">No transcript for this call.</p>;
  return (
    <ol className="space-y-2" aria-label="Call transcript">
      {turns.map((turn, i) => (
        <li key={i} className={cn('flex gap-2', turn.who === 'guest' && 'flex-row-reverse', turn.who === 'note' && 'justify-center')}>
          {turn.who !== 'note' && (
            <span className="mt-1 shrink-0 text-muted" aria-hidden>
              {turn.who === 'agent' ? <Bot className="h-4 w-4" /> : turn.who === 'staff' ? <Headset className="h-4 w-4" /> : <User className="h-4 w-4" />}
            </span>
          )}
          <p
            className={cn(
              'max-w-[85%] whitespace-pre-wrap rounded-lg px-3 py-2 text-sm',
              (turn.who === 'agent' || turn.who === 'staff') && 'bg-tint text-ink',
              turn.who === 'guest' && 'bg-emerald-600 text-white dark:bg-emerald-700',
              turn.who === 'note' && 'px-0 py-0 text-xs text-muted',
            )}
          >
            <span className="sr-only">{turn.who === 'agent' ? 'Assistant: ' : turn.who === 'staff' ? 'Staff: ' : turn.who === 'guest' ? 'Guest: ' : ''}</span>
            {turn.text}
          </p>
        </li>
      ))}
    </ol>
  );
}
