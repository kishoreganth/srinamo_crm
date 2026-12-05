import { useBookingRules } from '@/hooks/usePackages';
import { useEffect, useState } from 'react';
import { toast } from 'sonner';
import { navigate } from '@/lib/navigate';
import { useBooking, useUpdateBookingStatus, useCancelBooking, useUpdateBooking } from '@/hooks/useBookings';
import { useAvailableRooms } from '@/hooks/useRooms';
import { useFolioItems, usePayments, useAddFolioItem, useRecordPayment } from '@/hooks/useBilling';
import { formatCurrency, formatDate, formatDateTime, folioLineTotal, getStatusColor, getDaysBetween, formatStayDate } from '@/lib/utils';
import { openPrivateFile } from '@/lib/files';
import { displayPhone } from '@/lib/country-codes';
import { Card, CardHeader, CardTitle, CardContent } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Badge } from '@/components/ui/badge';
import { Tabs, TabsList, TabsTrigger, TabsContent } from '@/components/ui/tabs';
import { Table, TableHeader, TableBody, TableRow, TableHead, TableCell } from '@/components/ui/table';
import { Select, SelectTrigger, SelectValue, SelectContent, SelectItem } from '@/components/ui/select';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogFooter } from '@/components/ui/dialog';
import { Separator } from '@/components/ui/separator';
import { Skeleton } from '@/components/ui/skeleton';
import {
  ArrowLeft, User, BedDouble, Calendar, CreditCard, Plus, LogIn, LogOut as LogOutIcon, X as XIcon, Users, Upload, AlertTriangle, Pencil,
} from 'lucide-react';
import type { FolioCategory, PaymentMethod } from '@/types';
import api from '@/lib/api';
import { useMessages, useSendAction } from '@/hooks/useCrm';
import { useAuthStore } from '@/stores/auth.store';
import { AsyncButton } from '@/components/motion/async-button';
import { ConfirmDialog } from '@/components/motion/confirm-dialog';
import { CountUp } from '@/components/motion/count-up';
import { errorMessage, sendResultToast } from '@/lib/errors';

interface Props {
  bookingId: string;
}

export default function BookingDetailPage({ bookingId }: Props) {
  const { data: booking, isLoading } = useBooking(bookingId);
  const { data: folioItems } = useFolioItems(bookingId);
  const { data: payments } = usePayments(bookingId);
  const updateStatus = useUpdateBookingStatus();
  const cancelBooking = useCancelBooking();
  const addFolio = useAddFolioItem();
  const recordPayment = useRecordPayment();
  const sendAction = useSendAction();
  const { data: messages } = useMessages('BOOKING', bookingId);
  const isAdmin = useAuthStore((s) => s.user?.role) === 'ADMIN';
  const { data: rules } = useBookingRules();
  const freeAge = rules?.childFreeAge ?? 5;

  const [showAddCharge, setShowAddCharge] = useState(false);
  const [showPayment, setShowPayment] = useState(false);
  const [showCheckIn, setShowCheckIn] = useState(false);
  const [showCheckoutWarning, setShowCheckoutWarning] = useState(false);
  const [checkInAdults, setCheckInAdults] = useState(1);
  const [checkInChildren, setCheckInChildren] = useState(0);
  const [primaryIdFile, setPrimaryIdFile] = useState<File | null>(null);
  const [companions, setCompanions] = useState<{ name: string; file: File | null }[]>([]);
  const [uploading, setUploading] = useState(false);
  const [chargeDesc, setChargeDesc] = useState('');
  const [chargeAmount, setChargeAmount] = useState('');
  const [chargeCategory, setChargeCategory] = useState<FolioCategory>('EXTRA');
  const [paymentAmount, setPaymentAmount] = useState('');
  const [paymentMethod, setPaymentMethod] = useState<PaymentMethod>('CASH');
  const [paymentRef, setPaymentRef] = useState('');
  const [cancelOpen, setCancelOpen] = useState(false);
  // Set when the payment dialog was opened from the check-out warning: once the
  // payment saves, the guest is checked out and both dialogs are closed.
  const [checkoutAfterPay, setCheckoutAfterPay] = useState(false);
  const [showEdit, setShowEdit] = useState(false);
  const [editIn, setEditIn] = useState('');
  const [editOut, setEditOut] = useState('');
  const [editRoomId, setEditRoomId] = useState('');
  const [editAdults, setEditAdults] = useState(1);
  const [editChildren, setEditChildren] = useState(0);
  const [editNotes, setEditNotes] = useState('');
  const updateBooking = useUpdateBooking();
  const editSameDay = !!editIn && editIn === editOut;
  const editDatesOk = !!editIn && !!editOut && editOut >= editIn;
  const { data: freeRooms } = useAvailableRooms(
    showEdit && editDatesOk ? (editSameDay ? `${editIn}T00:00:00` : editIn) : undefined,
    showEdit && editDatesOk ? (editSameDay ? `${editOut}T23:59:00` : editOut) : undefined,
  );

  // Links from the dashboard open a dialog straight away: ?do=checkin|checkout|pay|edit
  const [handledAction, setHandledAction] = useState(false);
  useEffect(() => {
    if (!booking || handledAction) return;
    setHandledAction(true);
    const action = new URLSearchParams(window.location.search).get('do');
    if (!action) return;
    window.history.replaceState({}, '', window.location.pathname);
    const owed = Number(booking.totalAmount || 0) - Number(booking.paidAmount || 0);
    if (action === 'checkin' && booking.status === 'CONFIRMED') {
      setCheckInAdults(booking.adults || 1);
      setCheckInChildren(booking.children || 0);
      setShowCheckIn(true);
    } else if (action === 'checkout' && booking.status === 'CHECKED_IN') {
      if (owed !== 0) setShowCheckoutWarning(true);
      else setShowCheckoutConfirm(true);
    } else if (action === 'pay') {
      setPaymentAmount(owed > 0 ? String(owed) : '');
      setShowPayment(true);
    } else if (action === 'edit' && booking.status === 'CONFIRMED') {
      openEditFor(booking);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [booking, handledAction]);
  const [showCheckoutConfirm, setShowCheckoutConfirm] = useState(false);

  function openEditFor(b: NonNullable<typeof booking>) {
    setEditIn(String(b.checkIn).slice(0, 10));
    setEditOut(String(b.checkOut).slice(0, 10));
    setEditRoomId(b.roomId);
    setEditAdults(b.adults);
    setEditChildren(b.children);
    setEditNotes(b.specialRequests || '');
    setShowEdit(true);
  }

  if (isLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-64" />
        <div className="grid grid-cols-3 gap-4">
          <Skeleton className="h-40" />
          <Skeleton className="h-40" />
          <Skeleton className="h-40" />
        </div>
      </div>
    );
  }

  if (!booking) {
    return (
      <div className="flex flex-col items-center justify-center py-20">
        <p className="text-lg text-muted">Booking not found</p>
        <Button variant="outline" className="mt-4" onClick={() => navigate('/bookings')}>
          Back to Bookings
        </Button>
      </div>
    );
  }

  const nights = getDaysBetween(booking.checkIn, booking.checkOut);
  const paid = booking.paidAmount || 0;
  const balance = booking.totalAmount - paid;

  const handleCheckInClick = () => {
    setCheckInAdults(booking.adults || 1);
    setCheckInChildren(booking.children || 0);
    setPrimaryIdFile(null);
    setCompanions([]);
    setShowCheckIn(true);
  };

  const uploadFile = async (file: File): Promise<string> => {
    const formData = new FormData();
    formData.append('file', file);
    const res = await api.post('/upload/id-document', formData, {
      headers: { 'Content-Type': 'multipart/form-data' },
    });
    return res.data.url;
  };

  const handleCheckInSubmit = async () => {
    if (!primaryIdFile) {
      toast.error('Please upload primary guest ID proof');
      return;
    }
    setUploading(true);
    try {
      let primaryUrl: string | undefined;
      const companionData: { guestName: string; idDocumentUrl?: string }[] = [];
      // The desk collects ID at check-in. After saving, only an admin can open it.
      primaryUrl = await uploadFile(primaryIdFile!);
      for (const comp of companions) {
        if (comp.name.trim()) {
          let url: string | undefined;
          if (comp.file) url = await uploadFile(comp.file);
          companionData.push({ guestName: comp.name.trim(), idDocumentUrl: url });
        }
      }
      updateStatus.mutate(
        {
          id: bookingId,
          status: 'CHECKED_IN',
          actualAdults: checkInAdults,
          actualChildren: checkInChildren,
          primaryIdDocumentUrl: primaryUrl,
          companions: companionData.length > 0 ? companionData : undefined,
        },
        {
          onSuccess: () => {
            toast.success('Guest checked in successfully');
            setShowCheckIn(false);
          },
          onError: (err) => toast.error(errorMessage(err, 'Failed to check in')),
        }
      );
    } catch (err) {
      toast.error(errorMessage(err, 'Failed to upload documents'));
    } finally {
      setUploading(false);
    }
  };

  const handleCheckOut = () => {
    if (balance !== 0) {
      setShowCheckoutWarning(true);
    } else {
      setShowCheckoutConfirm(true);
    }
  };

  // force: admin override to check out while money is still owed.
  const performCheckout = (force = false) => {
    setShowCheckoutWarning(false);
    setShowCheckoutConfirm(false);
    updateStatus.mutate(
      { id: bookingId, status: 'CHECKED_OUT', force: force || undefined },
      {
        onSuccess: () => toast.success('Guest checked out'),
        onError: (err) => toast.error(errorMessage(err, 'Failed to check out')),
      }
    );
  };

  const addCompanion = () => setCompanions([...companions, { name: '', file: null }]);
  const removeCompanion = (i: number) => setCompanions(companions.filter((_, idx) => idx !== i));
  const updateCompanionName = (i: number, name: string) => {
    const updated = [...companions];
    updated[i] = { ...updated[i], name };
    setCompanions(updated);
  };
  const updateCompanionFile = (i: number, file: File | null) => {
    const updated = [...companions];
    updated[i] = { ...updated[i], file };
    setCompanions(updated);
  };

  const handleCancel = () => {
    cancelBooking.mutate(bookingId, {
      onSuccess: () => {
        setCancelOpen(false);
        toast.success('Booking cancelled');
      },
      onError: (err) => toast.error(errorMessage(err, 'Failed to cancel')),
    });
  };

  const handleAddCharge = () => {
    if (!chargeDesc || !chargeAmount) return;
    addFolio.mutate(
      { bookingId, description: chargeDesc, category: chargeCategory, amount: parseFloat(chargeAmount) },
      {
        onSuccess: () => {
          toast.success('Charge added');
          setShowAddCharge(false);
          setChargeDesc('');
          setChargeAmount('');
        },
        onError: (err) => toast.error(errorMessage(err, 'Failed to add charge')),
      }
    );
  };

  const openPayment = (thenCheckOut = false) => {
    setPaymentAmount(balance > 0 ? String(balance) : '');
    setPaymentRef('');
    setCheckoutAfterPay(thenCheckOut);
    setShowCheckoutWarning(false);
    setShowPayment(true);
  };

  const handleRecordPayment = () => {
    const amount = parseFloat(paymentAmount);
    if (!amount || amount <= 0) {
      toast.error('Enter the amount received');
      return;
    }
    recordPayment.mutate(
      { bookingId, amount, method: paymentMethod, transactionId: paymentRef || undefined },
      {
        onSuccess: () => {
          setShowPayment(false);
          setPaymentAmount('');
          setPaymentRef('');
          // Paid in full from the check-out warning: finish the check-out too.
          if (checkoutAfterPay && amount >= balance) {
            setCheckoutAfterPay(false);
            toast.success(`${formatCurrency(amount)} received`);
            performCheckout();
          } else {
            setCheckoutAfterPay(false);
            toast.success(`Payment of ${formatCurrency(amount)} recorded`);
          }
        },
        onError: (err) => toast.error(errorMessage(err, 'Failed to record payment')),
      }
    );
  };

  const handleSaveEdit = () => {
    if (!booking) return;
    if (!editDatesOk) {
      toast.error('Check-out must be on or after check-in');
      return;
    }
    const origIn = String(booking.checkIn).slice(0, 10);
    const origOut = String(booking.checkOut).slice(0, 10);
    const body: Parameters<typeof updateBooking.mutate>[0] = { id: bookingId };
    if (editIn !== origIn || editOut !== origOut) {
      body.checkIn = editSameDay ? `${editIn}T00:00:00` : editIn;
      body.checkOut = editSameDay ? `${editOut}T23:59:00` : editOut;
    }
    if (editRoomId && editRoomId !== booking.roomId) body.roomId = editRoomId;
    if (editAdults !== booking.adults) body.adults = editAdults;
    if (editChildren !== booking.children) body.children = editChildren;
    if (editNotes !== (booking.specialRequests || '')) body.specialRequests = editNotes;
    if (Object.keys(body).length === 1) {
      setShowEdit(false);
      return;
    }
    updateBooking.mutate(body, {
      onSuccess: () => {
        toast.success('Booking updated');
        setShowEdit(false);
      },
      onError: (err) => toast.error(errorMessage(err, 'Could not update the booking')),
    });
  };

  return (
    <div className="space-y-6 p-4 sm:p-6">
      <div className="flex items-center justify-between">
        <div className="flex items-center gap-4">
          <Button variant="ghost" size="icon" onClick={() => navigate('/bookings')}>
            <ArrowLeft className="h-5 w-5" />
          </Button>
          <div>
            <h2 className="text-xl font-bold">{booking.bookingCode}</h2>
            <Badge className={getStatusColor(booking.status)}>{booking.status.replaceAll('_', ' ').toLowerCase().replace(/\b\w/g, (letter) => letter.toUpperCase())}</Badge>
          </div>
        </div>
        <div className="flex gap-2">
          {booking.status === 'CONFIRMED' && (
            <Button variant="outline" onClick={() => openEditFor(booking)}>
              <Pencil className="h-4 w-4 mr-1" />
              Edit
            </Button>
          )}
          {booking.status === 'CONFIRMED' && (
            <Button onClick={handleCheckInClick} disabled={updateStatus.isPending}>
              <LogIn className="h-4 w-4 mr-1" />
              Check In
            </Button>
          )}
          {booking.status === 'CHECKED_IN' && (
            <Button onClick={handleCheckOut} disabled={updateStatus.isPending}>
              <LogOutIcon className="h-4 w-4 mr-1" />
              Check Out
            </Button>
          )}
          {(booking.status === 'CONFIRMED' || booking.status === 'CHECKED_IN') && (
            <Button variant="destructive" onClick={() => setCancelOpen(true)} disabled={cancelBooking.isPending}>
              <XIcon className="h-4 w-4 mr-1" />
              Cancel
            </Button>
          )}
        </div>
      </div>

      <div className="space-y-2">
        <p className="text-sm font-medium text-ink">Send WhatsApp</p>
        <div className="flex flex-wrap gap-2">
        {[
          ['confirmation', 'Confirmation'],
          ['pre-arrival', 'Check-in reminder'],
          ['review', 'Review request'],
        ].map(([path, label]) => (
          <Button
            key={path}
            size="sm"
            variant="outline"
            disabled={!booking.guest?.phone || booking.guest?.whatsappConsent === false}
            onClick={() => sendAction.mutate(
              { path: `/actions/bookings/${bookingId}/${path}` },
              {
                onSuccess: (result: { message?: { status?: string } }) => sendResultToast(result, label, toast),
                onError: (err) => toast.error(errorMessage(err, 'Could not send that message')),
              },
            )}
          >
            {label}
          </Button>
        ))}
        </div>
      </div>

      <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
        <Card>
          <CardContent className="flex items-start gap-3 pt-6">
            <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-tint text-accent">
              <User className="h-5 w-5" />
            </div>
            <div>
              <p className="text-sm text-muted">Guest</p>
              <button type="button" className="font-medium text-left hover:text-accent hover:underline" onClick={() => navigate(`/guests/${booking.guestId}`)}>
                {booking.guest?.firstName} {booking.guest?.lastName}
              </button>
              <p className="text-sm text-muted">{booking.guest?.phone ? displayPhone(booking.guest.phone) : ''}</p>
              <p className="text-sm text-muted">{booking.guest?.email}</p>
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="flex items-start gap-3 pt-6">
            <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-tint text-accent">
              <BedDouble className="h-5 w-5 text-accent" />
            </div>
            <div>
              <p className="text-sm text-muted">Rooms</p>
              <p className="font-medium">
                {(booking.rooms?.length ? booking.rooms : booking.room ? [booking.room] : [])
                  .map((room) => room.roomNumber)
                  .join(', ') || '-'}
              </p>
              {booking.amenities && booking.amenities.length > 0 && (
                <p className="text-sm text-muted">Amenities: {booking.amenities.map((item) => item.name).join(', ')}</p>
              )}
            </div>
          </CardContent>
        </Card>

        <Card>
          <CardContent className="flex items-start gap-3 pt-6">
            <div className="flex h-10 w-10 items-center justify-center rounded-lg bg-tint text-accent">
              <Calendar className="h-5 w-5" />
            </div>
            <div>
              <p className="text-sm text-muted">Stay</p>
              <p className="font-medium">{formatStayDate(booking.checkIn)}{formatStayDate(booking.checkIn) === formatStayDate(booking.checkOut) ? '' : ` - ${formatStayDate(booking.checkOut)}`}</p>
              {booking.package && (
                <p className="text-sm text-muted">
                  {booking.package.startsAt}–{booking.package.endsAt} · {formatCurrency(Number(booking.package.pricePerPerson))} per person
                </p>
              )}
              <p className="text-sm text-muted">
                {booking.package
                  ? 'Day package'
                  : formatStayDate(booking.checkIn) === formatStayDate(booking.checkOut)
                    ? 'Day visit'
                    : `${nights} night${nights > 1 ? 's' : ''}`}
                {(() => {
                  const adults = booking.actualAdults ?? booking.adults;
                  const children = booking.actualChildren ?? booking.children;
                  const people = adults + children;
                  return ` · ${people} ${people === 1 ? 'person' : 'people'}${children > 0 ? ` · ${adults} paying · ${children} under ${freeAge}` : ''}`;
                })()}
              </p>
              {booking.bookingGuests && booking.bookingGuests.length > 0 && (
                <p className="text-sm text-muted">Also: {booking.bookingGuests.map((bg) => bg.guestName).join(', ')}</p>
              )}
            </div>
          </CardContent>
        </Card>
      </div>

      {booking.status !== 'CONFIRMED' && (booking.actualAdults != null || (booking.bookingGuests && booking.bookingGuests.length > 0)) && (
        <Card>
          <CardContent className="pt-6">
            <div className="flex items-center gap-2 mb-3">
              <Users className="h-5 w-5 text-accent" />
              <h3 className="font-semibold">Guest Details at Check-In</h3>
            </div>
            <div className="flex gap-6 text-sm mb-3">
              <span>Adults: <strong>{booking.actualAdults ?? booking.adults}</strong></span>
              <span>Children: <strong>{booking.actualChildren ?? booking.children}</strong></span>
              <span>Total: <strong>{(booking.actualAdults ?? booking.adults) + (booking.actualChildren ?? booking.children)}</strong></span>
            </div>
            {isAdmin && booking.guest?.idDocumentUrl && (
              <div className="text-sm mb-2">
                <span className="text-muted">Primary ID: </span>
                <button type="button" onClick={() => openPrivateFile(booking.guest!.idDocumentUrl!)} className="text-accent hover:underline">View Document</button>
              </div>
            )}
            {booking.bookingGuests && booking.bookingGuests.length > 0 && (
              <div className="mt-3">
                <p className="text-sm font-medium text-ink mb-2">Additional Guests</p>
                <div className="space-y-1">
                  {booking.bookingGuests.map((bg: any) => (
                    <div key={bg.id} className="flex items-center justify-between text-sm bg-background/50 rounded px-3 py-1.5">
                      <span>{bg.guestName}</span>
                      {isAdmin && bg.idDocumentUrl && (
                        <button type="button" onClick={() => openPrivateFile(bg.idDocumentUrl)} className="text-accent hover:underline text-xs">View ID</button>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </CardContent>
        </Card>
      )}

      <Card>
        <CardContent className="flex items-center justify-between py-4">
          <div className="flex gap-8">
            <div>
              <p className="text-xs text-muted">Total</p>
              <p className="text-lg font-bold"><CountUp value={booking.totalAmount} format={formatCurrency} replay /></p>
            </div>
            <div>
              <p className="text-xs text-muted">Paid</p>
              <p className="text-lg font-bold text-accent"><CountUp value={paid} format={formatCurrency} replay /></p>
            </div>
            <div>
              <p className="text-xs text-muted">Balance</p>
              <p className={`text-lg font-bold ${balance > 0 ? 'text-danger' : 'text-accent'}`}>
                <CountUp value={balance} format={formatCurrency} replay />
              </p>
            </div>
          </div>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" onClick={() => setShowAddCharge(true)}>
              <Plus className="h-4 w-4 mr-1" />
              Add Charge
            </Button>
            <Button size="sm" onClick={() => openPayment(false)}>
              <CreditCard className="h-4 w-4 mr-1" />
              Record Payment
            </Button>
            <Button variant="outline" size="sm" onClick={() => navigate(`/billing/${bookingId}`)}>
              View Full Billing
            </Button>
          </div>
        </CardContent>
      </Card>

      <Tabs defaultValue="folio">
        <TabsList>
          <TabsTrigger value="folio">Folio ({folioItems?.length ?? 0})</TabsTrigger>
          <TabsTrigger value="payments">Payments ({payments?.length ?? 0})</TabsTrigger>
          <TabsTrigger value="messages">Messages ({messages?.length ?? 0})</TabsTrigger>
        </TabsList>

        <TabsContent value="folio">
          <Card>
            <CardContent className="pt-6">
              {!folioItems || folioItems.length === 0 ? (
                <p className="py-8 text-center text-sm text-muted">No charges yet</p>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Description</TableHead>
                      <TableHead>Category</TableHead>
                      <TableHead>Date</TableHead>
                      <TableHead className="text-right">Amount</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {folioItems.map((item) => (
                      <TableRow key={item.id}>
                        <TableCell>{item.description}</TableCell>
                        <TableCell>
                          <Badge variant="secondary">{item.category.charAt(0) + item.category.slice(1).toLowerCase()}</Badge>
                        </TableCell>
                        <TableCell>{formatDate(item.createdAt)}</TableCell>
                        <TableCell className={`text-right ${item.charged === false ? 'text-muted line-through' : ''}`}>{formatCurrency(folioLineTotal(item.amount, item.quantity))}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>
        </TabsContent>

        <TabsContent value="payments">
          <Card>
            <CardContent className="pt-6">
              {!payments || payments.length === 0 ? (
                <p className="py-8 text-center text-sm text-muted">No payments yet</p>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Date</TableHead>
                      <TableHead>Method</TableHead>
                      <TableHead>Reference</TableHead>
                      <TableHead className="text-right">Amount</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {payments.map((p) => (
                      <TableRow key={p.id}>
                        <TableCell>{formatDateTime(p.paidAt || p.createdAt)}</TableCell>
                        <TableCell>
                          <Badge variant="secondary">{p.method}</Badge>
                        </TableCell>
                        <TableCell>{p.transactionId || '-'}</TableCell>
                        <TableCell className="text-right font-medium text-accent">
                          {formatCurrency(p.amount)}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>
        </TabsContent>
        <TabsContent value="messages">
          <Card>
            <CardContent className="pt-6">
              {!messages?.length ? (
                <p className="py-8 text-center text-sm text-muted">No messages yet. Use the buttons above.</p>
              ) : (
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Template</TableHead>
                      <TableHead>To</TableHead>
                      <TableHead>Status</TableHead>
                      <TableHead>When</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {messages.map((m) => (
                      <TableRow key={m.id}>
                        <TableCell>{m.templateKey}</TableCell>
                        <TableCell>{m.toPhone}</TableCell>
                        <TableCell>{m.status}{m.error ? ` · ${m.error}` : ''}</TableCell>
                        <TableCell>{formatDateTime(m.createdAt)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>

      <Dialog open={showAddCharge} onOpenChange={setShowAddCharge}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Add Charge</DialogTitle>
          </DialogHeader>
          <div className="space-y-4">
            <div className="space-y-2">
              <Label>Description</Label>
              <Input value={chargeDesc} onChange={(e) => setChargeDesc(e.target.value)} placeholder="e.g. Extra bed" />
            </div>
            <div className="space-y-2">
              <Label>Category</Label>
              <Select value={chargeCategory} onValueChange={(v) => setChargeCategory(v as FolioCategory)}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="ROOM">Room</SelectItem>
                  <SelectItem value="FOOD">Food</SelectItem>
                  <SelectItem value="ACTIVITY">Activity</SelectItem>
                  <SelectItem value="EXTRA">Extra</SelectItem>
                  {isAdmin && <SelectItem value="CANCELLATION_FEE">Cancellation fee (cancelled / no-show only)</SelectItem>}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-2">
              <Label>Amount (INR)</Label>
              <Input type="number" value={chargeAmount} onChange={(e) => setChargeAmount(e.target.value)} />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setShowAddCharge(false)}>Cancel</Button>
            <AsyncButton onClick={handleAddCharge} pending={addFolio.isPending} failed={addFolio.isError}>
              Add Charge
            </AsyncButton>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={showPayment} onOpenChange={(open) => { setShowPayment(open); if (!open) setCheckoutAfterPay(false); }}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{checkoutAfterPay ? 'Collect payment and check out' : 'Record Payment'}</DialogTitle>
          </DialogHeader>
          <div className="space-y-4">
            <div className="space-y-2">
              <Label>Amount (INR)</Label>
              <Input
                type="number"
                value={paymentAmount}
                onChange={(e) => setPaymentAmount(e.target.value)}
                placeholder={balance.toString()}
              />
              {balance > 0 && <p className="text-xs text-muted">Balance due {formatCurrency(balance)}</p>}
            </div>
            <div className="space-y-2">
              <Label>Payment Method</Label>
              <Select value={paymentMethod} onValueChange={(v) => setPaymentMethod(v as PaymentMethod)}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="CASH">Cash</SelectItem>
                  <SelectItem value="CARD">Card</SelectItem>
                  <SelectItem value="UPI">UPI</SelectItem>
                  <SelectItem value="BANK_TRANSFER">Bank Transfer</SelectItem>
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-2">
              <Label>Reference (optional)</Label>
              <Input value={paymentRef} onChange={(e) => setPaymentRef(e.target.value)} placeholder="Transaction ID" />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => { setShowPayment(false); setCheckoutAfterPay(false); }}>Cancel</Button>
            <AsyncButton onClick={handleRecordPayment} pending={recordPayment.isPending || updateStatus.isPending} failed={recordPayment.isError}>
              {checkoutAfterPay ? 'Record & check out' : 'Record Payment'}
            </AsyncButton>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={showCheckIn} onOpenChange={setShowCheckIn}>
        <DialogContent className="max-w-lg">
          <DialogHeader>
            <DialogTitle>Check In &mdash; {booking.bookingCode}</DialogTitle>
          </DialogHeader>
          <div className="space-y-4">
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-2">
                <Label>Adults</Label>
                <Input type="number" min={1} value={checkInAdults} onChange={(e) => setCheckInAdults(parseInt(e.target.value) || 1)} />
              </div>
              <div className="space-y-2">
                <Label>Children</Label>
                <Input type="number" min={0} value={checkInChildren} onChange={(e) => setCheckInChildren(parseInt(e.target.value) || 0)} />
              </div>
            </div>

              <div className="space-y-2">
                <Separator />
                <Label className="flex items-center gap-1">
                  <Upload className="h-4 w-4" /> Primary Guest ID Proof <span className="text-danger">*</span>
                </Label>
                <p className="text-xs text-muted">{booking.guest?.firstName} {booking.guest?.lastName} — Aadhaar / PAN / Passport / DL / Voter ID{!isAdmin && '. After check-in only an admin can open it.'}</p>
                <Input
                  type="file"
                  accept="image/*,.pdf"
                  onChange={(e) => setPrimaryIdFile(e.target.files?.[0] || null)}
                />
              </div>

            <Separator />

            <div className="space-y-2">
              <div className="flex items-center justify-between">
                <Label>Additional Guests (Optional)</Label>
                <Button type="button" variant="outline" size="sm" onClick={addCompanion}>
                  <Plus className="h-3 w-3 mr-1" /> Add Guest
                </Button>
              </div>
              {companions.map((comp, i) => (
                <div key={i} className="flex gap-2 items-start p-3 bg-background/50 rounded-lg">
                  <div className="flex-1 space-y-2">
                    <Input placeholder="Guest name" value={comp.name} onChange={(e) => updateCompanionName(i, e.target.value)} />
                    <Input type="file" accept="image/*,.pdf" onChange={(e) => updateCompanionFile(i, e.target.files?.[0] || null)} />
                  </div>
                  <Button type="button" variant="ghost" size="icon" onClick={() => removeCompanion(i)}>
                    <XIcon className="h-4 w-4" />
                  </Button>
                </div>
              ))}
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setShowCheckIn(false)}>Cancel</Button>
            <AsyncButton onClick={handleCheckInSubmit} pending={uploading || updateStatus.isPending} failed={false} disabled={!primaryIdFile}>
              Complete Check-In
            </AsyncButton>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={showCheckoutWarning} onOpenChange={setShowCheckoutWarning}>
        <DialogContent withDescription>
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2">
              <AlertTriangle className="h-5 w-5 text-warning" />
              {balance > 0 ? 'Outstanding balance' : 'Guest has overpaid'}
            </DialogTitle>
            <DialogDescription>Check the bill before checking the guest out.</DialogDescription>
          </DialogHeader>
          {balance > 0 ? (
            <p className="text-sm text-muted">
              This booking has an outstanding balance of <strong className="text-danger">{formatCurrency(balance)}</strong>.
              {isAdmin ? ' Settle it now, or check out anyway as an admin override.' : ' Settle it before check-out. Only an admin can check out a guest who still owes money.'}
            </p>
          ) : (
            <p className="text-sm text-muted">
              Payments exceed the charges by <strong className="text-warning">{formatCurrency(-balance)}</strong>.
              An admin should record a refund, or check out anyway.
            </p>
          )}
          <DialogFooter className="gap-2">
            <Button variant="outline" onClick={() => setShowCheckoutWarning(false)}>Cancel</Button>
            {balance > 0 && (
              <Button onClick={() => openPayment(true)}>
                <CreditCard className="h-4 w-4 mr-1" /> Collect {formatCurrency(balance)} &amp; check out
              </Button>
            )}
            {(balance < 0 || isAdmin) && (
              <Button variant={balance > 0 ? 'destructive' : 'default'} onClick={() => performCheckout(balance > 0)} disabled={updateStatus.isPending}>
                {balance > 0 ? 'Check out with balance' : 'Proceed Anyway'}
              </Button>
            )}
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <ConfirmDialog
        open={showCheckoutConfirm}
        onOpenChange={setShowCheckoutConfirm}
        title="Check out this guest?"
        description="The bill is settled. The room goes to housekeeping for cleaning."
        confirmLabel="Check out"
        pending={updateStatus.isPending}
        onConfirm={() => performCheckout()}
      />

      <Dialog open={showEdit} onOpenChange={setShowEdit}>
        <DialogContent withDescription>
          <DialogHeader>
            <DialogTitle>Edit booking &mdash; {booking.bookingCode}</DialogTitle>
            <DialogDescription>Change the dates, room or number of people. The bill is re-priced automatically.</DialogDescription>
          </DialogHeader>
          <div className="space-y-4">
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-2">
                <Label>Check-in</Label>
                <Input type="date" value={editIn} onChange={(e) => { setEditIn(e.target.value); if (editOut < e.target.value) setEditOut(e.target.value); }} />
              </div>
              <div className="space-y-2">
                <Label>Check-out</Label>
                <Input type="date" value={editOut} min={editIn} onChange={(e) => setEditOut(e.target.value)} />
              </div>
            </div>
            <p className="text-xs text-muted">
              {editDatesOk ? (editSameDay ? 'Same-day visit (1 day)' : `${getDaysBetween(editIn, editOut)} day${getDaysBetween(editIn, editOut) > 1 ? 's' : ''}`) : 'Check-out must be on or after check-in'}
            </p>
            <div className="space-y-2">
              <Label>Room{(booking.rooms?.length ?? 0) > 1 ? ' (first room)' : ''}</Label>
              <Select value={editRoomId} onValueChange={setEditRoomId}>
                <SelectTrigger><SelectValue placeholder="Choose a room" /></SelectTrigger>
                <SelectContent>
                  {[
                    ...(booking.rooms?.length ? booking.rooms : booking.room ? [booking.room] : []),
                    ...(freeRooms ?? []).filter((r) => !(booking.rooms ?? []).some((own) => own.id === r.id) && r.id !== booking.roomId),
                  ].map((r) => (
                    <SelectItem key={r.id} value={r.id}>
                      {r.roomNumber}{r.roomType?.name ? ` · ${r.roomType.name}` : ''}{r.id === booking.roomId ? ' (current)' : ''}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              <p className="text-xs text-muted">Only rooms free on the new dates are listed.</p>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-2">
                <Label>Paying guests</Label>
                <Input type="number" min={0} value={editAdults} onChange={(e) => setEditAdults(Math.max(0, parseInt(e.target.value) || 0))} />
              </div>
              <div className="space-y-2">
                <Label>Children under {freeAge} (free)</Label>
                <Input type="number" min={0} value={editChildren} onChange={(e) => setEditChildren(Math.max(0, parseInt(e.target.value) || 0))} />
              </div>
            </div>
            <div className="space-y-2">
              <Label>Notes / special requests</Label>
              <Input value={editNotes} onChange={(e) => setEditNotes(e.target.value)} />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setShowEdit(false)}>Cancel</Button>
            <AsyncButton onClick={handleSaveEdit} pending={updateBooking.isPending} failed={updateBooking.isError} disabled={!editDatesOk}>
              Save changes
            </AsyncButton>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        open={cancelOpen}
        onOpenChange={setCancelOpen}
        title="Cancel this booking?"
        description="The stay is marked cancelled. This does not delete the guest."
        confirmLabel="Cancel booking"
        pending={cancelBooking.isPending}
        onConfirm={handleCancel}
      />
    </div>
  );
}
