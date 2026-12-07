import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import api from '@/lib/api';

export interface EmailRow {
  id: string;
  kind: 'booking-confirmation' | 'checkin-reminder' | 'call-alert' | 'test' | string;
  intendedTo?: string | null;
  toEmail?: string | null;
  subject: string;
  status: 'PENDING' | 'SENT' | 'FAILED' | 'SKIPPED' | string;
  error?: string | null;
  attempts: number;
  relatedType?: string | null;
  relatedId?: string | null;
  createdAt?: string | null;
  sentAt?: string | null;
}

export interface EmailStatus {
  enabled: boolean;
  configured: boolean;
  testMode: boolean;
  callAlertsTo?: string | null;
  senderName: string;
}

export function useEmailStatus() {
  return useQuery({ queryKey: ['emails', 'status'], queryFn: async () => (await api.get<EmailStatus>('/emails/status')).data });
}

export function useEmails(filters: { page: number; kind: string; status: string }) {
  return useQuery({
    queryKey: ['emails', filters],
    queryFn: async () => {
      const params: Record<string, string | number> = { page: filters.page, limit: 25 };
      if (filters.kind !== 'ALL') params.kind = filters.kind;
      if (filters.status !== 'ALL') params.status = filters.status;
      return (await api.get<{ data: EmailRow[]; total: number; page: number; limit: number }>('/emails', { params })).data;
    },
    refetchInterval: 30_000,
  });
}

export async function emailPreviewHtml(id: string): Promise<string> {
  return (await api.get<string>(`/emails/${id}/preview`, { responseType: 'text' })).data;
}

export function useResendEmail() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (id: string) => (await api.post<EmailRow>(`/emails/${id}/resend`)).data,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['emails'] }),
  });
}

export function useSendTestEmail() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (to: string) => (await api.post<EmailRow>('/emails/test', { to: to || null })).data,
    onSuccess: () => qc.invalidateQueries({ queryKey: ['emails'] }),
  });
}
