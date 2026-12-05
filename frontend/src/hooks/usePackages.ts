import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import api from '@/lib/api';
import type { DayPackage } from '@/types';

/** Active packages for booking screens. Settings passes true to also see hidden ones (admin only). */
export function usePackages(includeHidden = false) {
  return useQuery({
    queryKey: ['packages', includeHidden],
    queryFn: async () => {
      const res = await api.get<DayPackage[]>('/packages', { params: includeHidden ? { all: 1 } : {} });
      return res.data;
    },
  });
}

export type PackageInput = Omit<DayPackage, 'id'> & { id?: string };

export function useSavePackage() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (pkg: PackageInput) => {
      const res = pkg.id
        ? await api.patch<DayPackage>(`/packages/${pkg.id}`, pkg)
        : await api.post<DayPackage>('/packages', pkg);
      return res.data;
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ['packages'] }),
  });
}

/** Deletes an unused package; a package already on bookings is hidden instead. */
export function useDeletePackage() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: async (id: string) => {
      const res = await api.delete<{ deleted: boolean; hidden: boolean }>(`/packages/${id}`);
      return res.data;
    },
    onSuccess: () => qc.invalidateQueries({ queryKey: ['packages'] }),
  });
}

/** Rules the booking screens need: children below childFreeAge are free. */
export function useBookingRules() {
  return useQuery({
    queryKey: ['booking-rules'],
    queryFn: async () => {
      const res = await api.get<{ childFreeAge: number }>('/settings/booking-rules');
      return res.data;
    },
    staleTime: 5 * 60_000,
  });
}
