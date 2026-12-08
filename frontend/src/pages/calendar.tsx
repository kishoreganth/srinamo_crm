import { Fragment, useState, useMemo } from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import { Button } from '@/components/ui/button';
import { Card } from '@/components/ui/card';
import { Skeleton } from '@/components/ui/skeleton';
import { useCalendarData } from '@/hooks/useBookings';
import { useRooms } from '@/hooks/useRooms';
import { navigate } from '@/lib/navigate';
import { cn, getStatusColor, getStatusDot } from '@/lib/utils';
import type { Booking, InventoryBlock, Room } from '@/types';
import { useCreateBlock } from '@/hooks/useCrm';
import { toast } from 'sonner';
import PageHeader from '@/components/layout/page-header';
import { ErrorState } from '@/components/layout/empty-state';
import { errorMessage } from '@/lib/errors';

interface CalendarBooking extends Booking {
  startCol: number;
  span: number;
}

export default function CalendarPage() {
  const [currentDate, setCurrentDate] = useState(new Date());
  const year = currentDate.getFullYear();
  const month = currentDate.getMonth();

  const daysInMonth = new Date(year, month + 1, 0).getDate();
  const firstDay = new Date(year, month, 1).toISOString().split('T')[0];
  const lastDay = new Date(year, month, daysInMonth).toISOString().split('T')[0];

  const { data: calendarData, isLoading: calLoading, isError: calError, refetch: refetchCalendar } = useCalendarData(firstDay, lastDay);
  const { data: rooms, isLoading: roomsLoading, isError: roomsError, refetch: refetchRooms } = useRooms();
  const createBlock = useCreateBlock();

  const dates = useMemo(() =>
    Array.from({ length: daysInMonth }, (_, i) => {
      const d = new Date(year, month, i + 1);
      return { date: d, day: i + 1, weekday: d.toLocaleDateString('en', { weekday: 'short' }) };
    }),
  [year, month, daysInMonth]);

  const roomsByType = useMemo(() => {
    if (!rooms) return {};
    const grouped: Record<string, Room[]> = {};
    rooms.forEach((r) => {
      const typeName = r.roomType?.name || 'Room';
      if (!grouped[typeName]) grouped[typeName] = [];
      grouped[typeName].push(r);
    });
    return grouped;
  }, [rooms]);

  const bookingsByRoom = useMemo(() => {
    if (!calendarData?.bookings) return {};
    const map: Record<string, CalendarBooking[]> = {};
    calendarData.bookings.forEach((b) => {
      const checkIn = new Date(b.checkIn);
      const checkOut = new Date(b.checkOut);
      const startCol = Math.max(1, checkIn.getDate() - (checkIn.getMonth() === month && checkIn.getFullYear() === year ? 0 : checkIn.getDate()) + (checkIn.getMonth() < month || checkIn.getFullYear() < year ? 1 : checkIn.getDate()));
      const startDay = checkIn.getMonth() === month && checkIn.getFullYear() === year ? checkIn.getDate() : 1;
      const endDay = checkOut.getMonth() === month && checkOut.getFullYear() === year ? checkOut.getDate() : daysInMonth;
      const span = endDay - startDay + 1;
      if (!map[b.roomId]) map[b.roomId] = [];
      map[b.roomId].push({ ...b, startCol: startDay, span });
    });
    return map;
  }, [calendarData, month, year, daysInMonth]);

  const blocksByRoom = useMemo(() => {
    const map: Record<string, { id: string; startCol: number; span: number; source: string; label: string; title: string; enquiryId?: string | null }[]> = {};
    (calendarData?.blocks || []).forEach((blk: InventoryBlock) => {
      const start = new Date(blk.start);
      const end = new Date(blk.end);
      const startDay = start.getMonth() === month && start.getFullYear() === year ? start.getDate() : 1;
      const endDay = end.getMonth() === month && end.getFullYear() === year ? end.getDate() : daysInMonth;
      // A hold the AI assistant made: "Unpaid: <guest>", opening its enquiry.
      const guest = blk.enquiryId ? (blk.notes || '').replace(/^Unpaid reservation:\s*/, '').split(',')[0].trim() : '';
      const item = {
        id: blk.id, startCol: startDay, span: Math.max(1, endDay - startDay + 1), source: blk.source,
        label: blk.enquiryId ? `Unpaid: ${guest || 'reservation'}` : blk.source,
        title: blk.notes || blk.source,
        enquiryId: blk.enquiryId,
      };
      if (!blk.roomId) {
        (rooms || []).forEach((r) => {
          if (!map[r.id]) map[r.id] = [];
          map[r.id].push(item);
        });
      } else {
        if (!map[blk.roomId]) map[blk.roomId] = [];
        map[blk.roomId].push(item);
      }
    });
    return map;
  }, [calendarData, month, year, daysInMonth, rooms]);

  const prevMonth = () => setCurrentDate(new Date(year, month - 1, 1));
  const nextMonth = () => setCurrentDate(new Date(year, month + 1, 1));
  const goToday = () => setCurrentDate(new Date());

  if (calError || roomsError) {
    return <div className="p-6"><ErrorState message="The calendar could not be loaded." onRetry={() => { refetchCalendar(); refetchRooms(); }} /></div>;
  }

  if (calLoading || roomsLoading) {
    return <div className="p-6"><Skeleton className="h-[600px]" /></div>;
  }

  return (
    <div className="p-4 sm:p-6 space-y-4">
      <PageHeader title="Calendar" description="Tape chart. Click an empty cell to start a booking." />
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-2">
          <Button size="sm" variant="outline" onClick={prevMonth}><ChevronLeft className="h-4 w-4" /></Button>
          <h2 className="text-lg font-semibold min-w-[160px] text-center">
            {currentDate.toLocaleDateString('en', { month: 'long', year: 'numeric' })}
          </h2>
          <Button size="sm" variant="outline" onClick={nextMonth}><ChevronRight className="h-4 w-4" /></Button>
        </div>
        <div className="flex gap-2">
          <Button size="sm" variant="outline" onClick={() => {
            const start = new Date().toISOString();
            const end = new Date(Date.now() + 15 * 60 * 1000).toISOString();
            createBlock.mutate({ start, end, holdMinutes: 15, source: 'HOLD' }, { onSuccess: () => toast.success('15-minute hold placed'), onError: (err) => toast.error(errorMessage(err, 'Hold failed')) });
          }}>Hold 15 min</Button>
          <Button size="sm" variant="outline" onClick={goToday}>Today</Button>
        </div>
      </div>

      <Card className="overflow-auto">
        <div className="min-w-[1200px]">
          <div className="grid" style={{ gridTemplateColumns: `140px repeat(${daysInMonth}, 1fr)` }}>
            <div className="sticky left-0 z-10 bg-background/50 border-b border-r p-2 text-xs font-medium text-muted">
              Room
            </div>
            {dates.map((d) => (
              <div
                key={d.day}
                className={cn(
                  'border-b border-r p-1 text-center text-xs',
                  d.weekday === 'Sun' || d.weekday === 'Sat' ? 'bg-background/50' : 'bg-surface'
                )}
              >
                <div className="font-medium">{d.day}</div>
                <div className="text-muted">{d.weekday}</div>
              </div>
            ))}

            {Object.entries(roomsByType).map(([typeName, typeRooms]) => (
              <Fragment key={typeName}>
                <div
                  key={`header-${typeName}`}
                  className="sticky left-0 z-10 bg-background/70 border-b border-r px-2 py-1 text-xs font-semibold text-ink"
                  style={{ gridColumn: `1 / -1` }}
                >
                  {typeName}
                </div>
                {typeRooms.map((room) => (
                  <div key={room.id} className="contents">
                    <div className="sticky left-0 z-10 bg-surface border-b border-r px-2 py-2 text-sm font-medium">
                      {room.roomNumber}
                    </div>
                    <div
                      className="relative border-b"
                      style={{ gridColumn: `2 / -1`, display: 'grid', gridTemplateColumns: `repeat(${daysInMonth}, 1fr)` }}
                    >
                      {dates.map((d) => (
                        <div
                          key={d.day}
                          className="h-10 cursor-pointer border-r hover:bg-tint"
                          onClick={() => navigate(`/bookings/new?room=${room.id}&date=${year}-${String(month + 1).padStart(2, '0')}-${String(d.day).padStart(2, '0')}`)}
                        />
                      ))}
                      {blocksByRoom[room.id]?.map((blk) => (
                        <div
                          key={blk.id}
                          role={blk.enquiryId ? 'button' : undefined}
                          tabIndex={blk.enquiryId ? 0 : undefined}
                          onClick={blk.enquiryId ? () => navigate(`/enquiries/${blk.enquiryId}`) : undefined}
                          onKeyDown={blk.enquiryId ? (e) => { if (e.key === 'Enter') navigate(`/enquiries/${blk.enquiryId}`); } : undefined}
                          className={cn(
                            'absolute top-1 flex h-8 items-center truncate rounded-md px-2 text-xs',
                            getStatusColor('HOLD'),
                            blk.enquiryId && 'cursor-pointer border border-dashed border-amber-600/60',
                          )}
                          style={{
                            left: `${((blk.startCol - 1) / daysInMonth) * 100}%`,
                            width: `${(blk.span / daysInMonth) * 100}%`,
                          }}
                          title={blk.title}
                        >
                          {blk.label}
                        </div>
                      ))}
                      {bookingsByRoom[room.id]?.map((b) => (
                        <div
                          key={b.id}
                          className={cn(
                            'absolute top-1 flex h-8 cursor-pointer items-center truncate rounded-md px-2 text-xs',
                            getStatusColor(b.status)
                          )}
                          style={{
                            left: `${((b.startCol - 1) / daysInMonth) * 100}%`,
                            width: `${(b.span / daysInMonth) * 100}%`,
                          }}
                          title={`${b.guest?.firstName} ${b.guest?.lastName}`}
                          onClick={(e) => { e.stopPropagation(); navigate(`/bookings/${b.id}`); }}
                        >
                          {b.guest?.firstName} {b.guest?.lastName}
                        </div>
                      ))}
                    </div>
                  </div>
                ))}
              </Fragment>
            ))}
          </div>
        </div>
      </Card>

      <div className="flex gap-4 text-xs">
        <div className="flex items-center gap-1.5 text-ink"><div className={cn('h-3 w-3 rounded', getStatusDot('CONFIRMED'))} /> Confirmed</div>
        <div className="flex items-center gap-1.5 text-ink"><div className={cn('h-3 w-3 rounded', getStatusDot('CHECKED_IN'))} /> Checked In</div>
        <div className="flex items-center gap-1.5 text-ink"><div className={cn('h-3 w-3 rounded', getStatusDot('CHECKED_OUT'))} /> Checked Out</div>
        <div className="flex items-center gap-1.5 text-ink"><div className={cn('h-3 w-3 rounded', getStatusDot('HOLD'))} /> Block / OTA / Hold</div>
      </div>
    </div>
  );
}
