import { useState } from 'react';
import api from '@/lib/api';
import { toast } from 'sonner';
import { useBooking } from '@/hooks/useBookings';
import {
  useFolio, usePayments,
  useAddFolioItem, useRecordPayment, useRecordRefund, useGenerateInvoice,
} from '@/hooks/useBilling';
import { formatCurrency, formatDate, formatDateTime, folioLineTotal, getStatusColor, getDaysBetween, formatStayDate } from '@/lib/utils';
import { openPrivateFile } from '@/lib/files';
import { Card, CardHeader, CardTitle, CardContent } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Badge } from '@/components/ui/badge';
import { Table, TableHeader, TableBody, TableRow, TableHead, TableCell } from '@/components/ui/table';
import { Select, SelectTrigger, SelectValue, SelectContent, SelectItem } from '@/components/ui/select';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from '@/components/ui/dialog';
import { Separator } from '@/components/ui/separator';
import { Skeleton } from '@/components/ui/skeleton';
import { ErrorState } from '@/components/layout/empty-state';
import { navigate } from '@/lib/navigate';
import {
  ArrowLeft, Plus, CreditCard, FileText, Download, Receipt,
} from 'lucide-react';
import type { FolioCategory, PaymentMethod, InvoiceType } from '@/types';
import { AsyncButton } from '@/components/motion/async-button';
import { CountUp } from '@/components/motion/count-up';
import { errorMessage } from '@/lib/errors';
import { useAuthStore } from '@/stores/auth.store';

interface Props {
  bookingId?: string;
}

export default function BillingPage({ bookingId }: Props) {
  const { data: booking, isLoading: bookingLoading, isError: bookingError, refetch: refetchBooking } = useBooking(bookingId ?? '');
  const isAdmin = useAuthStore((s) => s.user?.role) === 'ADMIN';
  const { data: folioItems, isError: folioError, refetch: refetchFolio } = useFolio(bookingId ?? '');
  const { data: payments, isError: paymentsError, refetch: refetchPayments } = usePayments(bookingId ?? '');
  const addFolio = useAddFolioItem();
  const recordPayment = useRecordPayment();
  const recordRefund = useRecordRefund();
  const generateInvoice = useGenerateInvoice();

  const [showAddCharge, setShowAddCharge] = useState(false);
  const [showPayment, setShowPayment] = useState(false);
  const [showRefund, setShowRefund] = useState(false);
  const [chargeDesc, setChargeDesc] = useState('');
  const [chargeAmount, setChargeAmount] = useState('');
  const [chargeCategory, setChargeCategory] = useState<FolioCategory>('EXTRA');
  const [paymentAmount, setPaymentAmount] = useState('');
  const [paymentMethod, setPaymentMethod] = useState<PaymentMethod>('CASH');
  const [paymentRef, setPaymentRef] = useState('');

  const [code, setCode] = useState('');
  const [looking, setLooking] = useState(false);

  if (!bookingId) {
    return (
      <div className="mx-auto max-w-md space-y-4 p-6">
        <Receipt className="h-10 w-10 text-gold" />
        <h2 className="text-xl font-semibold text-ink">Find a folio</h2>
        <p className="text-sm text-muted">Enter a booking code from the latest 100 bookings.</p>
        <Input value={code} onChange={(e) => setCode(e.target.value)} placeholder="SNF-..." aria-label="Booking code" />
        <div className="flex gap-2">
          <Button
            disabled={looking || !code.trim()}
            onClick={async () => {
              setLooking(true);
              try {
                const res = await api.get<{ data: { id: string; bookingCode: string }[] }>('/bookings', { params: { limit: 100 } });
                const hit = res.data.data.find((row) => row.bookingCode.toLowerCase() === code.trim().toLowerCase());
                if (!hit) toast.error('No booking with that code in the latest 100');
                else navigate(`/billing/${hit.id}`);
              } catch (err) {
                toast.error(errorMessage(err, 'Could not search bookings'));
              } finally {
                setLooking(false);
              }
            }}
          >
            {looking ? 'Searching...' : 'Open folio'}
          </Button>
          <Button variant="outline" onClick={() => navigate('/bookings')}>Bookings</Button>
        </div>
      </div>
    );
  }

  if (bookingId && (bookingError || folioError || paymentsError)) {
    return (
      <div className="p-6">
        <ErrorState
          message="This folio could not be loaded."
          onRetry={() => { refetchBooking(); refetchFolio(); refetchPayments(); }}
        />
      </div>
    );
  }

  if (bookingLoading) {
    return (
      <div className="space-y-4">
        <Skeleton className="h-8 w-64" />
        <Skeleton className="h-40" />
        <Skeleton className="h-64" />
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

  const folioByCategory = (folioItems ?? []).reduce<Record<string, typeof folioItems>>((acc, item) => {
    const cat = item.category;
    if (!acc[cat]) acc[cat] = [];
    acc[cat]!.push(item);
    return acc;
  }, {});

  // The server marks each line charged or not (voided orders, cancelled stays).
  const subtotal = (folioItems ?? []).reduce((sum, i) => sum + (i.category === 'TAX' || i.charged === false ? 0 : folioLineTotal(i.amount, i.quantity)), 0);
  const taxItems = (folioItems ?? []).filter((i) => i.category === 'TAX');
  const taxTotal = taxItems.reduce((sum, i) => sum + i.amount, 0);
  const total = booking.totalAmount;
  const paid = booking.paidAmount;
  const balance = total - paid;

  const handleAddCharge = () => {
    if (!chargeDesc || !chargeAmount) return;
    addFolio.mutate(
      { bookingId: bookingId!, description: chargeDesc, category: chargeCategory, amount: parseFloat(chargeAmount) },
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

  const handleRecordPayment = () => {
    if (!paymentAmount) return;
    recordPayment.mutate(
      { bookingId: bookingId!, amount: parseFloat(paymentAmount), method: paymentMethod, transactionId: paymentRef || undefined },
      {
        onSuccess: () => {
          toast.success('Payment recorded');
          setShowPayment(false);
          setPaymentAmount('');
          setPaymentRef('');
        },
        onError: (err) => toast.error(errorMessage(err, 'Failed to record payment')),
      }
    );
  };

  const handleRefund = () => {
    if (!paymentAmount) return;
    recordRefund.mutate(
      { bookingId: bookingId!, amount: parseFloat(paymentAmount), method: paymentMethod },
      {
        onSuccess: () => {
          toast.success('Refund recorded');
          setShowRefund(false);
          setPaymentAmount('');
        },
        onError: (err) => toast.error(errorMessage(err, 'Refund was not recorded')),
      }
    );
  };

  const handleGenerateInvoice = (type: InvoiceType) => {
    generateInvoice.mutate(
      { bookingId: bookingId!, type },
      {
        onSuccess: (invoice) => {
          toast.success(`${type} invoice generated`);
          if (invoice?.pdfUrl) openPrivateFile(invoice.pdfUrl).catch((err) => toast.error(errorMessage(err, 'Invoice PDF could not be opened')));
        },
        onError: (err) => toast.error(errorMessage(err, 'Failed to generate invoice')),
      }
    );
  };

  return (
    <div className="space-y-6 p-4 sm:p-6">
      <div className="flex items-center justify-between">
        <Button variant="ghost" onClick={() => navigate(`/bookings/${bookingId}`)} className="gap-2">
          <ArrowLeft className="h-4 w-4" />
          Back to Booking
        </Button>
        <div className="flex gap-2">
          <Button variant="outline" onClick={() => handleGenerateInvoice('SIMPLE')} disabled={generateInvoice.isPending}>
            <FileText className="h-4 w-4 mr-1" />
            Simple Invoice
          </Button>
          <Button variant="outline" onClick={() => handleGenerateInvoice('GST')} disabled={generateInvoice.isPending}>
            <FileText className="h-4 w-4 mr-1" />
            GST Invoice
          </Button>
        </div>
      </div>

      <div className="flex items-center gap-4 rounded-xl border bg-surface p-4">
        <div>
          <p className="text-sm text-muted">Booking</p>
          <p className="font-bold">{booking.bookingCode}</p>
        </div>
        <Separator orientation="vertical" className="h-10" />
        <div>
          <p className="text-sm text-muted">Guest</p>
          <p className="font-medium">{booking.guest?.firstName} {booking.guest?.lastName}</p>
        </div>
        <Separator orientation="vertical" className="h-10" />
        <div>
          <p className="text-sm text-muted">Room</p>
          <p className="font-medium">{booking.room?.roomNumber}</p>
        </div>
        <Separator orientation="vertical" className="h-10" />
        <div>
          <p className="text-sm text-muted">Stay</p>
          <p className="font-medium">{formatStayDate(booking.checkIn)}{formatStayDate(booking.checkIn) === formatStayDate(booking.checkOut) ? '' : ` - ${formatStayDate(booking.checkOut)}`}</p>
        </div>
      </div>

      <div className="grid grid-cols-1 gap-6 lg:grid-cols-3">
        <div className="lg:col-span-2 space-y-4">
          <Card>
            <CardHeader>
              <div className="flex items-center justify-between">
                <CardTitle className="text-base">Folio Items</CardTitle>
                <Button size="sm" onClick={() => setShowAddCharge(true)}>
                  <Plus className="h-4 w-4 mr-1" />
                  Add Charge
                </Button>
              </div>
            </CardHeader>
            <CardContent>
              {Object.entries(folioByCategory).map(([category, items]) => (
                <div key={category} className="mb-4">
                  <h4 className="mb-2 text-sm font-semibold text-muted">{category}</h4>
                  <Table>
                    <TableBody>
                      {items!.map((item) => (
                        <TableRow key={item.id}>
                          <TableCell>{item.description}</TableCell>
                          <TableCell>{formatDate(item.createdAt)}</TableCell>
                          <TableCell className={`text-right font-medium ${item.charged === false ? 'text-muted line-through' : ''}`}>{formatCurrency(folioLineTotal(item.amount, item.quantity))}</TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </div>
              ))}
              {(!folioItems || folioItems.length === 0) && (
                <p className="py-6 text-center text-sm text-muted">No charges</p>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <div className="flex items-center justify-between">
                <CardTitle className="text-base">Payment History</CardTitle>
                <div className="flex gap-2">
                <Button size="sm" variant="outline" onClick={() => setShowRefund(true)}>Refund</Button>
                <Button size="sm" onClick={() => setShowPayment(true)}>
                  <CreditCard className="h-4 w-4 mr-1" />
                  Record Payment
                </Button>
                </div>
              </div>
            </CardHeader>
            <CardContent>
              {!payments || payments.length === 0 ? (
                <p className="py-6 text-center text-sm text-muted">No payments</p>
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
                        <TableCell><Badge variant="secondary">{p.method}</Badge></TableCell>
                        <TableCell>{p.transactionId || '-'}</TableCell>
                        <TableCell className={`text-right font-medium ${p.status === 'REFUNDED' ? 'text-danger' : 'text-success'}`}>{p.status === 'REFUNDED' ? '-' : ''}{formatCurrency(p.amount)}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader>
              <CardTitle className="text-base">Invoices</CardTitle>
            </CardHeader>
            <CardContent>
              <p className="py-4 text-center text-sm text-muted">
                Generate an invoice using the buttons above
              </p>
            </CardContent>
          </Card>
        </div>

        <div>
          <Card className="sticky top-24">
            <CardHeader>
              <CardTitle className="text-base">Billing Summary</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <div className="flex justify-between text-sm">
                <span className="text-muted">Subtotal</span>
                <span><CountUp value={subtotal - taxTotal} format={formatCurrency} replay /></span>
              </div>
              <div className="flex justify-between text-sm">
                <span className="text-muted">GST / Taxes</span>
                <span><CountUp value={taxTotal} format={formatCurrency} replay /></span>
              </div>
              <Separator />
              <div className="flex justify-between font-medium">
                <span>Total</span>
                <span><CountUp value={total} format={formatCurrency} replay /></span>
              </div>
              <div className="flex justify-between text-sm text-success">
                <span>Paid</span>
                <span><CountUp value={paid} format={formatCurrency} replay /></span>
              </div>
              <Separator />
              <div className={`flex justify-between text-lg font-bold ${balance > 0 ? 'text-danger' : 'text-success'}`}>
                <span>Balance Due</span>
                <span><CountUp value={balance} format={formatCurrency} replay /></span>
              </div>
            </CardContent>
          </Card>
        </div>
      </div>

      <Dialog open={showAddCharge} onOpenChange={setShowAddCharge}>
        <DialogContent>
          <DialogHeader><DialogTitle>Add Charge</DialogTitle></DialogHeader>
          <div className="space-y-4">
            <div className="space-y-2">
              <Label>Description</Label>
              <Input value={chargeDesc} onChange={(e) => setChargeDesc(e.target.value)} />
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
            <AsyncButton onClick={handleAddCharge} pending={addFolio.isPending} failed={addFolio.isError}>Add</AsyncButton>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={showPayment} onOpenChange={setShowPayment}>
        <DialogContent>
          <DialogHeader><DialogTitle>Record Payment</DialogTitle></DialogHeader>
          <div className="space-y-4">
            <div className="space-y-2">
              <Label>Amount (INR)</Label>
              <Input type="number" value={paymentAmount} onChange={(e) => setPaymentAmount(e.target.value)} />
            </div>
            <div className="space-y-2">
              <Label>Method</Label>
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
              <Label>Reference</Label>
              <Input value={paymentRef} onChange={(e) => setPaymentRef(e.target.value)} />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setShowPayment(false)}>Cancel</Button>
            <AsyncButton onClick={handleRecordPayment} pending={recordPayment.isPending} failed={recordPayment.isError}>Record</AsyncButton>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <Dialog open={showRefund} onOpenChange={setShowRefund}>
        <DialogContent>
          <DialogHeader><DialogTitle>Record refund</DialogTitle></DialogHeader>
          <div className="space-y-4">
            <div className="space-y-2">
              <Label>Amount (INR)</Label>
              <Input type="number" value={paymentAmount} onChange={(e) => setPaymentAmount(e.target.value)} />
            </div>
            <div className="space-y-2">
              <Label>Method</Label>
              <Select value={paymentMethod} onValueChange={(v) => setPaymentMethod(v as PaymentMethod)}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="CASH">Cash</SelectItem>
                  <SelectItem value="UPI">UPI</SelectItem>
                  <SelectItem value="CARD">Card</SelectItem>
                  <SelectItem value="BANK_TRANSFER">Bank Transfer</SelectItem>
                </SelectContent>
              </Select>
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setShowRefund(false)}>Cancel</Button>
            <AsyncButton onClick={handleRefund} pending={recordRefund.isPending} failed={recordRefund.isError}>Record refund</AsyncButton>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
