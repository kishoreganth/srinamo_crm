import { CalendarDays, BedDouble, IndianRupee, UserCheck, Plus, LogIn, LogOut, UserPlus } from 'lucide-react';
import { LineChart, Line, BarChart, Bar, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from 'recharts';
import { StatCard } from '@/components/ui/stat-card';
import { Card } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Skeleton } from '@/components/ui/skeleton';
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from '@/components/ui/table';
import { useQuery } from '@tanstack/react-query';
import api from '@/lib/api';
import { useDashboard, useOccupancyReport, useRevenueReport } from '@/hooks/useReports';
import { useHousekeepingBoard } from '@/hooks/useHousekeeping';
import { formatCurrency, formatDate, getStatusColor, getStatusDot, formatStayDate } from '@/lib/utils';
import { navigate } from '@/lib/navigate';
import { useAuthStore } from '@/stores/auth.store';
import PageHeader from '@/components/layout/page-header';
import { EmptyState, ErrorState } from '@/components/layout/empty-state';
import { ClipboardCheck } from 'lucide-react';
import { Reveal } from '@/components/motion/reveal';
import { Ticker } from '@/components/motion/ticker';
import { useReducedMotion } from '@/components/motion/reduced';

const chartTip = { background: 'var(--surface)', border: '1px solid var(--border)', borderRadius: 12, color: 'var(--text)' };

export default function DashboardPage() {
  const { data, isLoading, isError, refetch } = useDashboard();
  const { user } = useAuthStore();
  const isAdmin = user?.role === 'ADMIN';
  const { data: board } = useHousekeepingBoard();
  const reduceMotion = useReducedMotion();

  const now = new Date();
  const thirtyDaysAgo = new Date(now);
  thirtyDaysAgo.setDate(now.getDate() - 30);
  const sevenDaysAgo = new Date(now);
  sevenDaysAgo.setDate(now.getDate() - 7);
  const from30 = thirtyDaysAgo.toISOString().split('T')[0];
  const from7 = sevenDaysAgo.toISOString().split('T')[0];
  const to = now.toISOString().split('T')[0];

  const { data: occupancyData } = useOccupancyReport(from30, to, isAdmin);
  const { data: revenue } = useRevenueReport(from7, to, isAdmin);
  const { data: lowScores } = useQuery({
    queryKey: ['feedback', 'low'],
    queryFn: async () => (await api.get<Array<{ id: string; score: number; comment?: string; bookingId: string }>>('/feedback?maxScore=3')).data,
    enabled: isAdmin,
  });

  const pendingRooms = (Array.isArray(board) ? board : []).filter((room: { pendingTasks?: number }) => (room.pendingTasks ?? 0) > 0).slice(0, 5);

  // Check-in needs the guest's ID and check-out needs a settled bill, so both
  // open the booking with the right dialog ready instead of acting blind here.
  const openBooking = (id: string, action?: 'checkin' | 'checkout' | 'pay' | 'edit') =>
    navigate(`/bookings/${id}${action ? `?do=${action}` : ''}`);
  const today = new Date().toLocaleDateString('en-CA');

  if (isLoading) {
    return (
      <div className="space-y-6 p-4 sm:p-6">
        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-4">
          {[...Array(4)].map((_, i) => <Skeleton key={i} className="h-32" />)}
        </div>
        <Skeleton className="h-72" />
      </div>
    );
  }

  if (isError) return <div className="p-6"><ErrorState message="Dashboard could not be loaded." onRetry={() => refetch()} /></div>;

  return (
    <div className="space-y-6 p-4 sm:p-6">
      <PageHeader
        title="Today"
        description="Live occupancy, arrivals, and rooms."
        action={
          <>
            <Button onClick={() => navigate('/bookings/new')}><Plus className="h-4 w-4" /> New Booking</Button>
            <Button variant="outline" onClick={() => navigate('/guests')}><UserPlus className="h-4 w-4" /> New Guest</Button>
          </>
        }
      />

      <Reveal>
      <Ticker items={[
        (data?.todayArrivals?.length ?? 0) > 0 ? `${data?.todayArrivals?.length} arrivals today` : '',
        (data?.todayDepartures?.length ?? 0) > 0 ? `${data?.todayDepartures?.length} departures today` : '',
        (data?.pendingCheckIns ?? 0) > 0 ? `${data?.pendingCheckIns} check-ins pending` : '',
        pendingRooms.length > 0 ? `${pendingRooms.length} rooms need housekeeping` : '',
      ].filter(Boolean)} />
      </Reveal>

      <Reveal>
      <div className="grid grid-cols-1 gap-4 md:grid-cols-2 lg:grid-cols-4">
        <StatCard label="Today's Bookings" count={data?.bookingsToday ?? 0} icon={CalendarDays} onClick={() => navigate(`/bookings?from=${today}&to=${today}`)} />
        <StatCard label="Occupancy Rate" count={data?.occupancyRate ?? 0} format={(n) => `${Math.round(n)}%`} icon={BedDouble} onClick={() => navigate('/rooms')} />
        {isAdmin && <StatCard label="Revenue Today" count={data?.revenueToday ?? 0} format={formatCurrency} icon={IndianRupee} onClick={() => navigate('/reports')} />}
        <StatCard label="Pending Check-ins" count={data?.pendingCheckIns ?? 0} icon={UserCheck} onClick={() => navigate('/bookings?status=CONFIRMED')} />
      </div>
      </Reveal>

      {isAdmin && (lowScores?.length ?? 0) > 0 && (
        <Card className="p-5">
          <h3 className="mb-3 text-sm font-semibold text-ink">Low scores</h3>
          <div className="space-y-2">
            {lowScores!.map((row) => (
              <button key={row.id} type="button" className="block w-full rounded-lg px-2 py-1 text-left text-sm text-ink hover:bg-background" onClick={() => openBooking(row.bookingId)}>{row.score}/5 {row.comment || 'No comment'}</button>
            ))}
          </div>
        </Card>
      )}

      {isAdmin && (
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
          <Card className="p-5">
            <h3 className="mb-4 text-sm font-semibold text-ink">Occupancy, 30 days</h3>
            <ResponsiveContainer width="100%" height={240}>
              <LineChart data={occupancyData ?? []}>
                <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                <XAxis dataKey="date" tick={{ fontSize: 11, fill: 'var(--text-secondary)' }} tickFormatter={(v) => String(v).slice(5)} />
                <YAxis tick={{ fontSize: 11, fill: 'var(--text-secondary)' }} unit="%" />
                <Tooltip contentStyle={chartTip} formatter={(v: number) => [`${v}%`, 'Occupancy']} />
                <Line type="monotone" dataKey="rate" stroke="var(--accent)" strokeWidth={2} dot={false} isAnimationActive={!reduceMotion} animationDuration={400} />
              </LineChart>
            </ResponsiveContainer>
          </Card>
          <Card className="p-5">
            <h3 className="mb-4 text-sm font-semibold text-ink">Revenue this week</h3>
            <ResponsiveContainer width="100%" height={240}>
              <BarChart data={revenue?.rows ?? []}>
                <CartesianGrid strokeDasharray="3 3" stroke="var(--border)" />
                <XAxis dataKey="date" tick={{ fontSize: 11, fill: 'var(--text-secondary)' }} tickFormatter={(v) => String(v).slice(5)} />
                <YAxis tick={{ fontSize: 11, fill: 'var(--text-secondary)' }} />
                <Tooltip contentStyle={chartTip} formatter={(v: number) => [formatCurrency(v)]} />
                <Bar dataKey="room" fill="#1f6b45" radius={[4, 4, 0, 0]} isAnimationActive={!reduceMotion} animationDuration={400} />
                <Bar dataKey="food" fill="#8a6230" radius={[4, 4, 0, 0]} isAnimationActive={!reduceMotion} animationDuration={400} />
                <Bar dataKey="activities" fill="#3d6b8a" radius={[4, 4, 0, 0]} isAnimationActive={!reduceMotion} animationDuration={400} />
              </BarChart>
            </ResponsiveContainer>
          </Card>
        </div>
      )}

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Card className="p-5">
          <div className="mb-4 flex items-center justify-between">
            <h3 className="text-sm font-semibold text-ink">Today's arrivals</h3>
            <LogIn className="h-4 w-4 text-gold" />
          </div>
          {data?.todayArrivals?.length ? (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Guest</TableHead>
                  <TableHead>Room</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Action</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {data.todayArrivals.map((b) => (
                  <TableRow key={b.id} className="cursor-pointer" onClick={() => openBooking(b.id)}>
                    <TableCell className="font-medium">{b.guest?.firstName} {b.guest?.lastName}</TableCell>
                    <TableCell>{b.room?.roomNumber}</TableCell>
                    <TableCell><Badge className={getStatusColor(b.status)}>{b.status}</Badge></TableCell>
                    <TableCell>
                      {b.status === 'CONFIRMED' && (
                        <Button size="sm" variant="outline" onClick={(e) => { e.stopPropagation(); openBooking(b.id, 'checkin'); }}>Check in</Button>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : <EmptyState icon={LogIn} title="No arrivals today" />}
        </Card>

        <Card className="p-5">
          <div className="mb-4 flex items-center justify-between">
            <h3 className="text-sm font-semibold text-ink">Today's departures</h3>
            <LogOut className="h-4 w-4 text-gold" />
          </div>
          {data?.todayDepartures?.length ? (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Guest</TableHead>
                  <TableHead>Room</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Action</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {data.todayDepartures.map((b) => (
                  <TableRow key={b.id} className="cursor-pointer" onClick={() => openBooking(b.id)}>
                    <TableCell className="font-medium">{b.guest?.firstName} {b.guest?.lastName}</TableCell>
                    <TableCell>{b.room?.roomNumber}</TableCell>
                    <TableCell><Badge className={getStatusColor(b.status)}>{b.status}</Badge></TableCell>
                    <TableCell>
                      {b.status === 'CHECKED_IN' && (
                        <Button size="sm" variant="outline" onClick={(e) => { e.stopPropagation(); openBooking(b.id, 'checkout'); }}>Check out</Button>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          ) : <EmptyState icon={LogOut} title="No departures today" />}
        </Card>
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-2">
        <Card className="p-5">
          <h3 className="mb-4 text-sm font-semibold text-ink">Room status</h3>
          <div className="flex flex-wrap gap-4">
            {data?.roomStatusCounts?.map((s) => (
              <button type="button" key={s.status} onClick={() => navigate('/rooms')} className="motion-lift flex items-center gap-2 rounded-xl border border-line px-3 py-2 hover:border-accent">
                <div className={`h-4 w-4 rounded ${getStatusDot(s.status)}`} />
                <span className="text-sm text-muted">{s.status}</span>
                <span className="text-sm font-bold text-ink">{s.count}</span>
              </button>
            ))}
          </div>
        </Card>
        <Card className="p-5">
          <h3 className="mb-4 text-sm font-semibold text-ink">Pending housekeeping</h3>
          {pendingRooms.length ? (
            <ul className="space-y-2">
              {pendingRooms.map((room: { id: string; roomNumber: string; pendingTasks: number }) => (
                <li key={room.id} className="flex cursor-pointer items-center justify-between rounded-lg px-2 py-1 text-sm hover:bg-background" onClick={() => navigate('/housekeeping')}>
                  <span className="text-ink">Room {room.roomNumber}</span>
                  <Badge variant="warning">{room.pendingTasks} open</Badge>
                </li>
              ))}
            </ul>
          ) : <EmptyState icon={ClipboardCheck} title="No open tasks" />}
          <Button variant="ghost" className="mt-2" onClick={() => navigate('/housekeeping')}>Open board</Button>
        </Card>
      </div>

      <Card className="p-5">
        <h3 className="mb-4 text-sm font-semibold text-ink">Recent bookings</h3>
        {data?.recentBookings?.length ? (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Code</TableHead>
                <TableHead>Guest</TableHead>
                <TableHead>Room</TableHead>
                <TableHead>Check-in</TableHead>
                <TableHead>Status</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {data.recentBookings.map((b) => (
                <TableRow key={b.id} className="cursor-pointer" onClick={() => navigate(`/bookings/${b.id}`)}>
                  <TableCell className="font-mono text-sm">{b.bookingCode}</TableCell>
                  <TableCell>{b.guest?.firstName} {b.guest?.lastName}</TableCell>
                  <TableCell>{b.room?.roomNumber}</TableCell>
                  <TableCell>{formatStayDate(b.checkIn)}</TableCell>
                  <TableCell><Badge className={getStatusColor(b.status)}>{b.status}</Badge></TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        ) : <EmptyState icon={CalendarDays} title="No recent bookings" />}
      </Card>
    </div>
  );
}
