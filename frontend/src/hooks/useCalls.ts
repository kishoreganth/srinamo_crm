import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import api from '@/lib/api';

/** A call the Zoft AI assistant answered or made, copied into the CRM by the worker. */
export interface VoiceCall {
  id: string;
  zoftCallId: string;
  agentId?: string | null;
  direction: string;
  customerNumber?: string | null;
  businessNumber?: string | null;
  fromNumber?: string | null;
  toNumber?: string | null;
  customerName?: string | null;
  startedAt?: string | null;
  durationSec?: number | null;
  status?: string | null;
  handledBy?: string | null;
  callbackCount: number;
  shortSummary?: string | null;
  recordingState: 'PENDING' | 'STORED' | 'NONE' | 'FAILED' | string;
  enquiry?: {
    id: string;
    callerName: string;
    phone: string;
    status?: string | null;
    enquiryType?: string | null;
    preferredCheckIn?: string | null;
    preferredCheckOut?: string | null;
    adults?: number | null;
    children?: number | null;
    foodPreference?: string | null;
  } | null;
  guest?: { id: string; name: string } | null;
}

export interface TranscriptTurnData {
  who: 'agent' | 'guest' | 'staff' | 'note';
  text: string;
}

export interface CallAction {
  what: string;
  details: unknown;
  /** Whether it went through: held means the voice layer was still waiting for the caller to confirm a value. */
  outcome?: { status: 'done' | 'held' | 'failed' | 'unknown'; note: string };
}

export interface CallLeg {
  id: string;
  kind?: string | null;
  staffName?: string | null;
  fromNumber?: string | null;
  toNumber?: string | null;
  status?: string | null;
  startedAt?: string | null;
  answeredAt?: string | null;
  endedAt?: string | null;
  durationSec?: number | null;
  summary?: string | null;
  shortSummary?: string | null;
  turns: TranscriptTurnData[];
  recordingState: string;
}

export interface VoiceCallDetail extends VoiceCall {
  agentVersionId?: string | null;
  ultravoxCallId?: string | null;
  twilioCallSid?: string | null;
  billedSec?: number | null;
  carrierStatus?: string | null;
  aiStatus?: string | null;
  telephonyProvider?: string | null;
  summary?: string | null;
  turns?: TranscriptTurnData[];
  actions?: CallAction[];
  legs?: CallLeg[];
  syncedAt?: string | null;
  zoftUpdatedAt?: string | null;
  /** Admins only: Zoft's own record of the call (costs and short-lived links removed). */
  zoftRecord?: Record<string, unknown> | null;
  sentiment?: string | null;
  recordingMime?: string | null;
  recordingBytes?: number | null;
  recordingError?: string | null;
}

export interface CallFilters {
  page?: number;
  q?: string;
  direction?: string;
  linked?: string;
  from?: string;
  to?: string;
}

export interface SyncJob {
  name: 'zoft_enquiries' | 'zoft_calls';
  lastRunAt?: string | null;
  lastSuccessAt?: string | null;
  lastError?: string | null;
  lastResult?: Record<string, unknown> | null;
}

export interface SyncStatus {
  enabled: boolean;
  configured: boolean;
  assistants: number;
  callsInCrm: number;
  includesTestCalls: boolean;
  recordingsWaiting: number;
  recordingsFailed: number;
  jobs: SyncJob[];
}

export interface CallActivity {
  id: string;
  at?: string | null;
  action: string;
  entity: string;
  userId?: string | null;
  callId?: string | null;
  callStartedAt?: string | null;
  callFrom?: string | null;
  user: string;
  detail?: string | null;
}

export function useCalls(filters: CallFilters) {
  return useQuery({
    queryKey: ['calls', filters],
    // A new search or filter keeps the current list on screen until its results arrive, so the page
    // (and the search box being typed in) is not swapped for a loading placeholder.
    placeholderData: keepPreviousData,
    queryFn: async () => {
      const params: Record<string, string | number> = { page: filters.page || 1, limit: 25 };
      if (filters.q) params.q = filters.q;
      if (filters.direction && filters.direction !== 'ALL') params.direction = filters.direction;
      if (filters.linked && filters.linked !== 'ALL') params.linked = filters.linked;
      if (filters.from) params.from = filters.from;
      if (filters.to) params.to = filters.to;
      const res = await api.get<{ data: VoiceCall[]; total: number; page: number; limit: number }>('/calls', { params });
      return res.data;
    },
    refetchInterval: 60_000,
  });
}

export function useCall(id?: string) {
  return useQuery({
    queryKey: ['calls', 'one', id],
    queryFn: async () => (await api.get<VoiceCallDetail>(`/calls/${id}`)).data,
    enabled: !!id,
    // Opening a call is written to the audit log: don't reopen it behind the user's back.
    refetchOnWindowFocus: false,
    staleTime: 5 * 60_000,
  });
}

export function useSyncStatus(enabled = true) {
  return useQuery({
    queryKey: ['calls', 'sync-status'],
    queryFn: async () => (await api.get<SyncStatus>('/calls/sync-status')).data,
    enabled,
    refetchInterval: 60_000,
  });
}

export function useRunSync() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async () => (await api.post<Record<string, Record<string, unknown>>>('/calls/sync', { job: 'all' })).data,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['calls'] });
      qc.invalidateQueries({ queryKey: ['enquiries'] });
    },
  });
}

export interface ActivityFilters {
  page: number;
  action?: string;
  userId?: string;
  from?: string;
  to?: string;
}

export function activityParams(f: ActivityFilters): Record<string, string | undefined> {
  return { action: f.action, userId: f.userId, from: f.from || undefined, to: f.to || undefined };
}

export function useCallActivity(filters: ActivityFilters, enabled: boolean) {
  return useQuery({
    queryKey: ['calls', 'activity', filters],
    queryFn: async () => {
      const params: Record<string, string | number> = { page: filters.page, limit: 50 };
      for (const [k, v] of Object.entries(activityParams(filters))) if (v && v !== 'ALL') params[k] = v;
      return (await api.get<{ data: CallActivity[]; total: number; page: number; limit: number; staff: { id: string; name: string }[] }>('/calls/activity', { params })).data;
    },
    enabled,
  });
}

export interface SyncRunRow {
  id: string;
  job: string;
  startedAt: string;
  finishedAt?: string | null;
  by: string;
  result?: Record<string, unknown> | null;
  error?: string | null;
}

export function useSyncRuns(page: number, enabled: boolean) {
  return useQuery({
    queryKey: ['calls', 'sync-runs', page],
    queryFn: async () => (await api.get<{ data: SyncRunRow[]; total: number; page: number; limit: number }>('/calls/sync-runs', { params: { page, limit: 50 } })).data,
    enabled,
  });
}

export function useCallAudit(id: string | undefined, enabled: boolean) {
  return useQuery({
    queryKey: ['calls', 'audit', id],
    queryFn: async () => (await api.get<CallActivity[]>(`/calls/${id}/audit`)).data,
    enabled: enabled && !!id,
  });
}

/** For a call the assistant could not save: create its enquiry, pre-filled from what it heard. */
export function useCreateEnquiryFromCall() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (callId: string) => (await api.post<{ enquiryId: string; prefilled: boolean }>(`/calls/${callId}/enquiry`)).data,
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['calls'] });
      qc.invalidateQueries({ queryKey: ['enquiries'] });
    },
  });
}
