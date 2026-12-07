import { useState, useEffect, lazy, Suspense, Component, type ReactNode, type ErrorInfo } from 'react';
import Sidebar from './sidebar';
import Header from './header';
import { Skeleton } from '@/components/ui/skeleton';
import { ErrorState } from './empty-state';
import { useAuthStore } from '@/stores/auth.store';
import { Ambience } from '@/components/motion/ambience';

const DashboardPage = lazy(() => import('@/pages/dashboard'));
const BookingsPage = lazy(() => import('@/pages/bookings/index'));
const NewBookingPage = lazy(() => import('@/pages/bookings/new'));
const BookingDetailPage = lazy(() => import('@/pages/bookings/[id]'));
const CalendarPage = lazy(() => import('@/pages/calendar'));
const RoomsPage = lazy(() => import('@/pages/rooms'));
const GuestsPage = lazy(() => import('@/pages/guests/index'));
const GuestDetailPage = lazy(() => import('@/pages/guests/[id]'));
const RestaurantPage = lazy(() => import('@/pages/restaurant/index'));
const KitchenPage = lazy(() => import('@/pages/restaurant/kitchen'));
const HousekeepingPage = lazy(() => import('@/pages/housekeeping'));
const ActivitiesPage = lazy(() => import('@/pages/activities'));
const ReportsPage = lazy(() => import('@/pages/reports'));
const BillingPage = lazy(() => import('@/pages/billing'));
const SettingsPage = lazy(() => import('@/pages/settings'));
const LeadsPage = lazy(() => import('@/pages/leads'));
const EnquiriesPage = lazy(() => import('@/pages/enquiries/index'));
const NewEnquiryPage = lazy(() => import('@/pages/enquiries/new'));
const EnquiryDetailPage = lazy(() => import('@/pages/enquiries/[id]'));
const CallsPage = lazy(() => import('@/pages/calls/index'));
const CallDetailPage = lazy(() => import('@/pages/calls/[id]'));
const EmailsPage = lazy(() => import('@/pages/emails'));
const PartnersPage = lazy(() => import('@/pages/partners'));
const EventsPage = lazy(() => import('@/pages/events'));

function PageSkeleton() {
  return (
    <div className="p-6 space-y-4">
      <Skeleton className="h-8 w-48" />
      <div className="grid grid-cols-4 gap-4">
        <Skeleton className="h-32" />
        <Skeleton className="h-32" />
        <Skeleton className="h-32" />
        <Skeleton className="h-32" />
      </div>
      <Skeleton className="h-64" />
    </div>
  );
}

const routes: Record<string, { component: React.LazyExoticComponent<React.ComponentType<any>>; title: string }> = {
  '/dashboard': { component: DashboardPage, title: 'Dashboard' },
  '/bookings/new': { component: NewBookingPage, title: 'New Booking' },
  '/bookings': { component: BookingsPage, title: 'Bookings' },
  '/enquiries/new': { component: NewEnquiryPage, title: 'New enquiry' },
  '/enquiries': { component: EnquiriesPage, title: 'Enquiry' },
  '/calls': { component: CallsPage, title: 'AI calls' },
  '/emails': { component: EmailsPage, title: 'Emails' },
  '/leads': { component: LeadsPage, title: 'Leads' },
  '/events': { component: EventsPage, title: 'Events' },
  '/partners': { component: PartnersPage, title: 'Partners' },
  '/calendar': { component: CalendarPage, title: 'Calendar' },
  '/rooms': { component: RoomsPage, title: 'Rooms' },
  '/guests': { component: GuestsPage, title: 'Guests' },
  '/restaurant/kitchen': { component: KitchenPage, title: 'Kitchen Display' },
  '/restaurant': { component: RestaurantPage, title: 'Restaurant' },
  '/housekeeping': { component: HousekeepingPage, title: 'Housekeeping' },
  '/activities': { component: ActivitiesPage, title: 'Activities' },
  '/billing': { component: BillingPage, title: 'Billing' },
  '/reports': { component: ReportsPage, title: 'Reports' },
  '/settings': { component: SettingsPage, title: 'Settings' },
};

function resolveRoute(path: string): { component: React.LazyExoticComponent<React.ComponentType<any>>; title: string } {
  if (routes[path]) return routes[path];
  if (path.startsWith('/bookings/new')) return routes['/bookings/new'];
  if (path.startsWith('/bookings/')) return { component: BookingDetailPage, title: 'Booking Details' };
  if (path.startsWith('/enquiries/new')) return routes['/enquiries/new'];
  if (path.startsWith('/enquiries/')) return { component: EnquiryDetailPage, title: 'Enquiry' };
  if (path.startsWith('/calls/')) return { component: CallDetailPage, title: 'AI call' };
  if (path.startsWith('/guests/') && path !== '/guests') return { component: GuestDetailPage, title: 'Guest Profile' };
  if (path.startsWith('/billing/') && path !== '/billing') return { component: BillingPage, title: 'Billing' };
  if (path.startsWith('/restaurant/kitchen')) return routes['/restaurant/kitchen'];
  if (path.startsWith('/restaurant')) return routes['/restaurant'];
  return routes['/dashboard'];
}

const adminOnlyRoutes = ['/reports', '/leads', '/events', '/partners', '/settings', '/emails'];

class PageBoundary extends Component<{ children: ReactNode; resetKey: string }, { error: Error | null }> {
  state = { error: null as Error | null };
  static getDerivedStateFromError(error: Error) {
    return { error };
  }
  componentDidCatch(error: Error, info: ErrorInfo) {
    console.error('Page crash:', error, info.componentStack);
  }
  componentDidUpdate(prev: { resetKey: string }) {
    if (prev.resetKey !== this.props.resetKey && this.state.error) this.setState({ error: null });
  }
  render() {
    if (this.state.error) {
      return <div className="p-6"><ErrorState message={this.state.error.message} onRetry={() => this.setState({ error: null })} /></div>;
    }
    return this.props.children;
  }
}

export default function AppLayout() {
  const [currentPath, setCurrentPath] = useState(window.location.pathname);
  const { user } = useAuthStore();

  useEffect(() => {
    const handlePopState = () => setCurrentPath(window.location.pathname);
    const syncHidden = () => document.documentElement.classList.toggle('tab-hidden', document.hidden);
    window.addEventListener('popstate', handlePopState);
    document.addEventListener('visibilitychange', syncHidden);
    return () => {
      window.removeEventListener('popstate', handlePopState);
      document.removeEventListener('visibilitychange', syncHidden);
    };
  }, []);

  const blocked = user?.role !== 'ADMIN' && adminOnlyRoutes.includes(currentPath);
  const knownNonAdmin = Boolean(user) && blocked;
  useEffect(() => {
    // Keep the address bar honest: a receptionist sent to an admin page sees the dashboard at /dashboard.
    if (knownNonAdmin) {
      window.history.replaceState(null, '', '/dashboard');
      setCurrentPath('/dashboard');
    }
  }, [knownNonAdmin]);
  const effectivePath = blocked ? '/dashboard' : currentPath;

  const { component: PageComponent, title } = resolveRoute(effectivePath);

  const pageProps: Record<string, string> = {};
  if (effectivePath.startsWith('/bookings/') && effectivePath !== '/bookings/new') {
    pageProps.bookingId = effectivePath.replace('/bookings/', '');
  } else if (effectivePath.startsWith('/enquiries/') && effectivePath !== '/enquiries/new') {
    pageProps.enquiryId = effectivePath.replace('/enquiries/', '');
  } else if (effectivePath.startsWith('/calls/')) {
    pageProps.callId = effectivePath.replace('/calls/', '');
  } else if (effectivePath.startsWith('/guests/') && effectivePath !== '/guests') {
    pageProps.guestId = effectivePath.replace('/guests/', '');
  } else if (effectivePath.startsWith('/billing/') && effectivePath !== '/billing') {
    pageProps.bookingId = effectivePath.replace('/billing/', '');
  }

  return (
    <div className="page-bg flex h-screen overflow-hidden">
      <Ambience />
      <div className="relative z-10 flex min-h-0 min-w-0 flex-1">
      <Sidebar currentPath={effectivePath} />
      <div className="flex min-w-0 flex-1 flex-col overflow-hidden">
        <Header title={title} />
        <main className="min-w-0 flex-1 overflow-x-hidden overflow-y-auto">
          <PageBoundary resetKey={effectivePath}>
            <Suspense fallback={<PageSkeleton />}>
              <PageComponent {...pageProps} />
            </Suspense>
          </PageBoundary>
        </main>
      </div>
      </div>
    </div>
  );
}
