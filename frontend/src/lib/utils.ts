import { type ClassValue, clsx } from 'clsx';
import { extendTailwindMerge } from 'tailwind-merge';

const twMerge = extendTailwindMerge({
  extend: {
    theme: {
      colors: [
        'ink', 'muted', 'surface', 'background', 'foreground', 'accent', 'danger', 'success', 'warning', 'gold', 'tint', 'line',
        'status-available', 'status-available-fg', 'status-occupied', 'status-occupied-fg',
        'status-cleaning', 'status-cleaning-fg', 'status-maintenance', 'status-maintenance-fg',
        'status-inspected', 'status-inspected-fg', 'status-neutral', 'status-neutral-fg',
      ],
    },
  },
});

export function cn(...inputs: ClassValue[]) {
  return twMerge(clsx(inputs));
}

/** WALK_IN -> "Walk in", LAWN -> "Lawn". For showing stored codes to people. */
export function enumLabel(code?: string | null): string {
  if (!code) return '';
  const text = code.replace(/_/g, ' ').toLowerCase();
  return text.charAt(0).toUpperCase() + text.slice(1);
}

// Same rule as backend services/folio.py line_total: no quantity is one unit, 0 is zero.
export function folioLineTotal(amount: number, quantity?: number | null): number {
  const qty = quantity === undefined || quantity === null ? 1 : Math.max(quantity, 0);
  return amount * qty;
}

export function formatCurrency(amount: number): string {
  return new Intl.NumberFormat('en-IN', {
    style: 'currency',
    currency: 'INR',
    maximumFractionDigits: 0,
  }).format(amount);
}

export function formatDate(date: string | Date): string {
  return new Intl.DateTimeFormat('en-IN', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
  }).format(new Date(date));
}

/** Stay dates (check-in / check-out) are calendar days stored at UTC midnight:
 *  read them in UTC so a same-day visit ending 23:59 never shows as the next day. */
export function formatStayDate(date: string | Date): string {
  return new Intl.DateTimeFormat('en-IN', { day: '2-digit', month: 'short', year: 'numeric', timeZone: 'UTC' }).format(new Date(date));
}

export function formatDateTime(date: string | Date): string {
  return new Intl.DateTimeFormat('en-IN', {
    day: '2-digit',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }).format(new Date(date));
}

export function roleLabel(role?: string) {
  if (role === 'ADMIN') return 'Admin';
  if (role === 'RECEPTIONIST') return 'Receptionist';
  return role ?? '';
}

const available = 'bg-status-available text-status-available-fg';
const occupied = 'bg-status-occupied text-status-occupied-fg';
const cleaning = 'bg-status-cleaning text-status-cleaning-fg';
const maintenance = 'bg-status-maintenance text-status-maintenance-fg';
const inspected = 'bg-status-inspected text-status-inspected-fg';
const neutral = 'bg-status-neutral text-status-neutral-fg';

const statusPairs: Record<string, string> = {
  AVAILABLE: available,
  CONFIRMED: available,
  PAID: available,
  READY: available,
  SERVED: available,
  COMPLETED: available,
  OCCUPIED: occupied,
  CHECKED_IN: occupied,
  IN_PROGRESS: occupied,
  CLEANING: cleaning,
  PENDING: cleaning,
  PLACED: cleaning,
  PREPARING: cleaning,
  PARTIAL: cleaning,
  HOLD: cleaning,
  MAINTENANCE: maintenance,
  CANCELLED: maintenance,
  UNPAID: maintenance,
  INSPECTED: inspected,
  CHECKED_OUT: neutral,
  NO_SHOW: neutral,
  NEW: available,
  FOLLOW_UP: cleaning,
  QUOTED: occupied,
  CONVERTED: inspected,
  LOST: maintenance,
};

export function getStatusColor(status: string): string {
  return statusPairs[status] ?? neutral;
}

export function getStatusDot(status: string): string {
  const pair = getStatusColor(status);
  return pair.split(' ').find((token) => token.startsWith('bg-')) ?? 'bg-status-neutral';
}

export function getInitials(name: string): string {
  return name
    .split(' ')
    .map((n) => n[0])
    .join('')
    .toUpperCase()
    .slice(0, 2);
}

export function getDaysBetween(start: string | Date, end: string | Date): number {
  const s = new Date(start);
  const e = new Date(end);
  return Math.ceil((e.getTime() - s.getTime()) / (1000 * 60 * 60 * 24));
}
