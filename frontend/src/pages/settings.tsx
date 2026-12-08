import { useEffect, useState } from 'react';
import { toast } from 'sonner';
import { useRoomTypes, useCreateRoomType, useUpdateRoomType } from '@/hooks/useRooms';
import { useMenuItems, useCreateMenuItem, useUpdateMenuItem } from '@/hooks/useRestaurant';
import { useActivities, useCreateActivity, useUpdateActivity } from '@/hooks/useActivities';
import { useAuthStore } from '@/stores/auth.store';
import { formatCurrency } from '@/lib/utils';
import { Card, CardHeader, CardTitle, CardContent } from '@/components/ui/card';
import { Button } from '@/components/ui/button';
import { AsyncButton } from '@/components/motion/async-button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Badge } from '@/components/ui/badge';
import { Table, TableHeader, TableBody, TableRow, TableHead, TableCell } from '@/components/ui/table';
import { Tabs, TabsList, TabsTrigger, TabsContent } from '@/components/ui/tabs';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogFooter } from '@/components/ui/dialog';
import { Select, SelectTrigger, SelectValue, SelectContent, SelectItem } from '@/components/ui/select';
import { Switch } from '@/components/ui/switch';
import { Textarea } from '@/components/ui/textarea';
import { Skeleton } from '@/components/ui/skeleton';
import { navigate } from '@/lib/navigate';
import api from '@/lib/api';
import { Plus, Pencil, ShieldAlert } from 'lucide-react';
import PageHeader from '@/components/layout/page-header';
import type { RoomType, MenuItem, Activity, Amenity, DayPackage } from '@/types';
import { useAmenities, useDisableAmenity, useSaveAmenity } from '@/hooks/useAmenities';
import { useDeletePackage, usePackages, useSavePackage } from '@/hooks/usePackages';
import { errorMessage } from '@/lib/errors';
import { LanguageSelect } from '@/components/language-select';
import { ConfirmDialog } from '@/components/motion/confirm-dialog';

function RoomTypesTab() {
  const { data: roomTypes, isLoading } = useRoomTypes();
  const createMutation = useCreateRoomType();
  const updateMutation = useUpdateRoomType();
  const [showForm, setShowForm] = useState(false);
  const [editing, setEditing] = useState<RoomType | null>(null);
  const [form, setForm] = useState({ name: '', description: '', maxOccupancy: '2', basePrice: '' });

  const openCreate = () => {
    setEditing(null);
    setForm({ name: '', description: '', maxOccupancy: '2', basePrice: '' });
    setShowForm(true);
  };

  const openEdit = (rt: RoomType) => {
    setEditing(rt);
    setForm({
      name: rt.name,
      description: rt.description || '',
      maxOccupancy: String(rt.maxOccupancy),
      basePrice: String(rt.basePrice),
    });
    setShowForm(true);
  };

  const handleSubmit = () => {
    const payload = {
      name: form.name,
      description: form.description,
      maxOccupancy: parseInt(form.maxOccupancy),
      basePrice: parseFloat(form.basePrice),
    };
    if (editing) {
      updateMutation.mutate({ id: editing.id, ...payload }, {
        onSuccess: () => { toast.success('Room type updated'); setShowForm(false); },
        onError: (err) => toast.error(errorMessage(err, 'Failed to update')),
      });
    } else {
      createMutation.mutate(payload, {
        onSuccess: () => { toast.success('Room type created'); setShowForm(false); },
        onError: (err) => toast.error(errorMessage(err, 'Failed to create')),
      });
    }
  };

  if (isLoading) return <Skeleton className="h-48" />;

  return (
    <div className="space-y-4">
      <div className="flex justify-end">
        <Button onClick={openCreate}><Plus className="h-4 w-4 mr-1" />Add Room Type</Button>
      </div>
      <Card>
        <CardContent className="pt-4">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Name</TableHead>
                <TableHead>Description</TableHead>
                <TableHead className="text-center">Max Occupancy</TableHead>
                <TableHead className="text-right">Base Price</TableHead>
                <TableHead className="w-16" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {(!roomTypes || roomTypes.length === 0) ? (
                <TableRow><TableCell colSpan={5} className="text-center text-muted">No room types</TableCell></TableRow>
              ) : roomTypes.map((rt: RoomType) => (
                <TableRow key={rt.id}>
                  <TableCell className="font-medium">{rt.name}</TableCell>
                  <TableCell className="text-sm text-muted">{rt.description || '-'}</TableCell>
                  <TableCell className="text-center">{rt.maxOccupancy}</TableCell>
                  <TableCell className="text-right">{formatCurrency(rt.basePrice)}</TableCell>
                  <TableCell>
                    <Button variant="ghost" size="icon" onClick={() => openEdit(rt)}>
                      <Pencil className="h-4 w-4" />
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
      <Dialog open={showForm} onOpenChange={setShowForm}>
        <DialogContent>
          <DialogHeader><DialogTitle>{editing ? 'Edit' : 'New'} Room Type</DialogTitle></DialogHeader>
          <div className="space-y-4">
            <div className="space-y-1"><Label>Name</Label><Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></div>
            <div className="space-y-1"><Label>Description</Label><Textarea value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></div>
            <div className="grid grid-cols-2 gap-4">
              <div className="space-y-1"><Label>Max Occupancy</Label><Input type="number" value={form.maxOccupancy} onChange={(e) => setForm({ ...form, maxOccupancy: e.target.value })} /></div>
              <div className="space-y-1"><Label>Base Price (INR)</Label><Input type="number" value={form.basePrice} onChange={(e) => setForm({ ...form, basePrice: e.target.value })} /></div>
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setShowForm(false)}>Cancel</Button>
            <AsyncButton onClick={handleSubmit} pending={createMutation.isPending || updateMutation.isPending} failed={createMutation.isError || updateMutation.isError}>
              Save
            </AsyncButton>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function MenuItemsTab() {
  const { data: items, isLoading } = useMenuItems();
  const createMutation = useCreateMenuItem();
  const updateMutation = useUpdateMenuItem();
  const [showForm, setShowForm] = useState(false);
  const [editing, setEditing] = useState<MenuItem | null>(null);
  const [form, setForm] = useState({ name: '', category: '', description: '', price: '', isVeg: true });

  const openCreate = () => {
    setEditing(null);
    setForm({ name: '', category: '', description: '', price: '', isVeg: true });
    setShowForm(true);
  };

  const openEdit = (item: MenuItem) => {
    setEditing(item);
    setForm({
      name: item.name,
      category: item.category,
      description: item.description || '',
      price: String(item.price),
      isVeg: item.isVeg,
    });
    setShowForm(true);
  };

  const handleSubmit = () => {
    const payload = {
      name: form.name,
      category: form.category,
      description: form.description,
      price: parseFloat(form.price),
      isVeg: form.isVeg,
    };
    if (editing) {
      updateMutation.mutate({ id: editing.id, ...payload }, {
        onSuccess: () => { toast.success('Menu item updated'); setShowForm(false); },
        onError: (err) => toast.error(errorMessage(err, 'Failed to update')),
      });
    } else {
      createMutation.mutate(payload, {
        onSuccess: () => { toast.success('Menu item created'); setShowForm(false); },
        onError: (err) => toast.error(errorMessage(err, 'Failed to create')),
      });
    }
  };

  if (isLoading) return <Skeleton className="h-48" />;

  return (
    <div className="space-y-4">
      <div className="flex justify-end">
        <Button onClick={openCreate}><Plus className="h-4 w-4 mr-1" />Add Menu Item</Button>
      </div>
      <Card>
        <CardContent className="pt-4">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Name</TableHead>
                <TableHead>Category</TableHead>
                <TableHead className="text-center">Type</TableHead>
                <TableHead className="text-right">Price</TableHead>
                <TableHead className="w-16" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {(!items || items.length === 0) ? (
                <TableRow><TableCell colSpan={5} className="text-center text-muted">No menu items</TableCell></TableRow>
              ) : items.map((item: MenuItem) => (
                <TableRow key={item.id}>
                  <TableCell className="font-medium">{item.name}</TableCell>
                  <TableCell><Badge variant="secondary">{item.category}</Badge></TableCell>
                  <TableCell className="text-center">
                    <Badge variant={item.isVeg ? 'default' : 'destructive'}>
                      {item.isVeg ? 'Veg' : 'Non-Veg'}
                    </Badge>
                  </TableCell>
                  <TableCell className="text-right">{formatCurrency(item.price)}</TableCell>
                  <TableCell>
                    <Button variant="ghost" size="icon" onClick={() => openEdit(item)}>
                      <Pencil className="h-4 w-4" />
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
      <Dialog open={showForm} onOpenChange={setShowForm}>
        <DialogContent>
          <DialogHeader><DialogTitle>{editing ? 'Edit' : 'New'} Menu Item</DialogTitle></DialogHeader>
          <div className="space-y-4">
            <div className="space-y-1"><Label>Name</Label><Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></div>
            <div className="space-y-1">
              <Label>Category</Label>
              <Select value={form.category} onValueChange={(v) => setForm({ ...form, category: v })}>
                <SelectTrigger><SelectValue placeholder="Select category" /></SelectTrigger>
                <SelectContent>
                  {['Starters', 'Main Course', 'Breads', 'Beverages', 'Desserts'].map((c) => (
                    <SelectItem key={c} value={c}>{c}</SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
            <div className="space-y-1"><Label>Description</Label><Textarea value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></div>
            <div className="grid grid-cols-2 gap-4">
              <div className="space-y-1"><Label>Price (INR)</Label><Input type="number" value={form.price} onChange={(e) => setForm({ ...form, price: e.target.value })} /></div>
              <div className="flex items-center gap-3 pt-6">
                <Switch checked={form.isVeg} onCheckedChange={(v) => setForm({ ...form, isVeg: v })} />
                <Label>{form.isVeg ? 'Vegetarian' : 'Non-Vegetarian'}</Label>
              </div>
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setShowForm(false)}>Cancel</Button>
            <AsyncButton onClick={handleSubmit} pending={createMutation.isPending || updateMutation.isPending} failed={createMutation.isError || updateMutation.isError}>
              Save
            </AsyncButton>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

function ActivitiesTab() {
  const { data: activities, isLoading } = useActivities();
  const createMutation = useCreateActivity();
  const updateMutation = useUpdateActivity();
  const [showForm, setShowForm] = useState(false);
  const [editing, setEditing] = useState<Activity | null>(null);
  const [form, setForm] = useState({ name: '', description: '', price: '', maxParticipants: '10', duration: '' });

  const openCreate = () => {
    setEditing(null);
    setForm({ name: '', description: '', price: '', maxParticipants: '10', duration: '' });
    setShowForm(true);
  };

  const openEdit = (a: Activity) => {
    setEditing(a);
    setForm({
      name: a.name,
      description: a.description || '',
      price: String(a.price),
      maxParticipants: String(a.maxParticipants),
      duration: String(a.duration || ''),
    });
    setShowForm(true);
  };

  const handleSubmit = () => {
    const payload = {
      name: form.name,
      description: form.description,
      price: parseFloat(form.price),
      maxParticipants: parseInt(form.maxParticipants),
      duration: form.duration,
    };
    if (editing) {
      updateMutation.mutate({ id: editing.id, ...payload }, {
        onSuccess: () => { toast.success('Activity updated'); setShowForm(false); },
        onError: (err) => toast.error(errorMessage(err, 'Failed to update')),
      });
    } else {
      createMutation.mutate(payload, {
        onSuccess: () => { toast.success('Activity created'); setShowForm(false); },
        onError: (err) => toast.error(errorMessage(err, 'Failed to create')),
      });
    }
  };

  if (isLoading) return <Skeleton className="h-48" />;

  return (
    <div className="space-y-4">
      <div className="flex justify-end">
        <Button onClick={openCreate}><Plus className="h-4 w-4 mr-1" />Add Activity</Button>
      </div>
      <Card>
        <CardContent className="pt-4">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Name</TableHead>
                <TableHead>Description</TableHead>
                <TableHead className="text-center">Max Participants</TableHead>
                <TableHead>Duration</TableHead>
                <TableHead className="text-right">Price</TableHead>
                <TableHead className="w-16" />
              </TableRow>
            </TableHeader>
            <TableBody>
              {(!activities || activities.length === 0) ? (
                <TableRow><TableCell colSpan={6} className="text-center text-muted">No activities</TableCell></TableRow>
              ) : activities.map((a: Activity) => (
                <TableRow key={a.id}>
                  <TableCell className="font-medium">{a.name}</TableCell>
                  <TableCell className="text-sm text-muted">{a.description || '-'}</TableCell>
                  <TableCell className="text-center">{a.maxParticipants}</TableCell>
                  <TableCell>{a.duration || '-'}</TableCell>
                  <TableCell className="text-right">{formatCurrency(a.price)}</TableCell>
                  <TableCell>
                    <Button variant="ghost" size="icon" onClick={() => openEdit(a)}>
                      <Pencil className="h-4 w-4" />
                    </Button>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
      <Dialog open={showForm} onOpenChange={setShowForm}>
        <DialogContent>
          <DialogHeader><DialogTitle>{editing ? 'Edit' : 'New'} Activity</DialogTitle></DialogHeader>
          <div className="space-y-4">
            <div className="space-y-1"><Label>Name</Label><Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></div>
            <div className="space-y-1"><Label>Description</Label><Textarea value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} /></div>
            <div className="grid grid-cols-3 gap-4">
              <div className="space-y-1"><Label>Price (INR)</Label><Input type="number" value={form.price} onChange={(e) => setForm({ ...form, price: e.target.value })} /></div>
              <div className="space-y-1"><Label>Max Participants</Label><Input type="number" value={form.maxParticipants} onChange={(e) => setForm({ ...form, maxParticipants: e.target.value })} /></div>
              <div className="space-y-1"><Label>Duration</Label><Input value={form.duration} onChange={(e) => setForm({ ...form, duration: e.target.value })} placeholder="e.g. 2 hours" /></div>
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setShowForm(false)}>Cancel</Button>
            <AsyncButton onClick={handleSubmit} pending={createMutation.isPending || updateMutation.isPending} failed={createMutation.isError || updateMutation.isError}>
              Save
            </AsyncButton>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

interface StaffUser {
  id: string;
  name: string;
  email: string;
  role: 'ADMIN' | 'RECEPTIONIST';
  isActive: boolean;
}

function StaffTab() {
  const [users, setUsers] = useState<StaffUser[]>([]);
  const [loading, setLoading] = useState(true);
  const [open, setOpen] = useState(false);
  const [creating, setCreating] = useState(false);
  const [createFailed, setCreateFailed] = useState(false);
  const [form, setForm] = useState({ name: '', email: '', password: '', role: 'RECEPTIONIST' as StaffUser['role'] });
  const [pwUser, setPwUser] = useState<StaffUser | null>(null);
  const [pw, setPw] = useState({ password: '', confirm: '' });
  const [pwSaving, setPwSaving] = useState(false);
  const pwError = pw.password.length > 0 && pw.password.length < 8
    ? 'At least 8 characters'
    : pw.confirm && pw.confirm !== pw.password ? 'The two passwords do not match' : '';

  const savePassword = async () => {
    if (!pwUser) return;
    setPwSaving(true);
    try {
      await api.post(`/users/${pwUser.id}/password`, { password: pw.password });
      toast.success(`Password changed for ${pwUser.name}. Tell them the new password in person.`);
      setPwUser(null);
      setPw({ password: '', confirm: '' });
    } catch (err) {
      toast.error(errorMessage(err, 'Could not change the password'));
    } finally {
      setPwSaving(false);
    }
  };

  const activate = async (id: string) => {
    try {
      await api.patch(`/users/${id}/activate`);
      toast.success('Account reactivated');
      await load();
    } catch (err) {
      toast.error(errorMessage(err, 'Could not reactivate'));
    }
  };

  const load = async () => {
    setLoading(true);
    try {
      const res = await api.get<StaffUser[]>('/users');
      setUsers(res.data);
    } catch (err) {
      toast.error(errorMessage(err, 'Could not load staff'));
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => { void load(); }, []);

  const create = async () => {
    setCreateFailed(false);
    setCreating(true);
    try {
      await api.post('/users', form);
      toast.success('Staff account created');
      setOpen(false);
      setForm({ name: '', email: '', password: '', role: 'RECEPTIONIST' });
      await load();
    } catch (err) {
      setCreateFailed(true);
      toast.error(errorMessage(err, 'Could not create the account'));
    } finally {
      setCreating(false);
    }
  };

  const deactivate = async (id: string) => {
    try {
      await api.patch(`/users/${id}/deactivate`);
      toast.success('Account deactivated');
      await load();
    } catch (err) {
      toast.error(errorMessage(err, 'Could not deactivate'));
    }
  };

  return (
    <Card>
      <CardHeader className="flex flex-row items-center justify-between">
        <CardTitle className="text-base">Staff</CardTitle>
        <Button size="sm" onClick={() => setOpen(true)}><Plus className="h-4 w-4" /> Add staff</Button>
      </CardHeader>
      <CardContent>
        {loading ? <Skeleton className="h-24" /> : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Name</TableHead>
                <TableHead>Email</TableHead>
                <TableHead>Role</TableHead>
                <TableHead>Status</TableHead>
                <TableHead />
              </TableRow>
            </TableHeader>
            <TableBody>
              {users.map((u) => (
                <TableRow key={u.id}>
                  <TableCell className="font-medium">{u.name}</TableCell>
                  <TableCell>{u.email}</TableCell>
                  <TableCell><Badge variant="secondary">{u.role === 'ADMIN' ? 'Admin' : 'Receptionist'}</Badge></TableCell>
                  <TableCell><Badge variant={u.isActive ? 'success' : 'outline'}>{u.isActive ? 'Active' : 'Inactive'}</Badge></TableCell>
                  <TableCell className="text-right space-x-1 whitespace-nowrap">
                    <Button size="sm" variant="outline" onClick={() => { setPw({ password: '', confirm: '' }); setPwUser(u); }}>Set password</Button>
                    {u.isActive
                      ? <Button size="sm" variant="ghost" onClick={() => deactivate(u.id)}>Deactivate</Button>
                      : <Button size="sm" variant="ghost" onClick={() => activate(u.id)}>Reactivate</Button>}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </CardContent>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent>
          <DialogHeader><DialogTitle>New staff</DialogTitle></DialogHeader>
          <div className="space-y-3">
            <div className="space-y-1"><Label>Name</Label><Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} /></div>
            <div className="space-y-1"><Label>Email</Label><Input type="email" value={form.email} onChange={(e) => setForm({ ...form, email: e.target.value })} /></div>
            <div className="space-y-1">
              <Label>Password</Label>
              <Input type="password" value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })} />
              <p className="text-xs text-muted">At least 8 characters. Only an admin can change it later.</p>
            </div>
            <div className="space-y-1">
              <Label>Role</Label>
              <Select value={form.role} onValueChange={(role) => setForm({ ...form, role: role as StaffUser['role'] })}>
                <SelectTrigger><SelectValue /></SelectTrigger>
                <SelectContent>
                  <SelectItem value="RECEPTIONIST">Receptionist</SelectItem>
                  <SelectItem value="ADMIN">Admin</SelectItem>
                </SelectContent>
              </Select>
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setOpen(false)}>Cancel</Button>
            <AsyncButton pending={creating} failed={createFailed} disabled={!form.name || !form.email || form.password.length < 8} onClick={create}>Create</AsyncButton>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <Dialog open={!!pwUser} onOpenChange={(value) => { if (!value) setPwUser(null); }}>
        <DialogContent>
          <DialogHeader><DialogTitle>Set password for {pwUser?.name}</DialogTitle></DialogHeader>
          <div className="space-y-3">
            <p className="text-sm text-muted">{pwUser?.email}. The old password no longer signs in. To lock someone out at once, use Deactivate.</p>
            <div className="space-y-1"><Label>New password</Label><Input type="password" autoComplete="new-password" value={pw.password} onChange={(e) => setPw({ ...pw, password: e.target.value })} /></div>
            <div className="space-y-1"><Label>Type it again</Label><Input type="password" autoComplete="new-password" value={pw.confirm} onChange={(e) => setPw({ ...pw, confirm: e.target.value })} /></div>
            {pwError && <p className="text-xs text-danger">{pwError}</p>}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setPwUser(null)}>Cancel</Button>
            <AsyncButton pending={pwSaving} failed={false} disabled={pw.password.length < 8 || pw.password !== pw.confirm} onClick={savePassword}>Save password</AsyncButton>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </Card>
  );
}

function WhatsAppTab() {
  const [phone, setPhone] = useState('');
  const [language, setLanguage] = useState<'en' | 'ta'>('en');
  const [busy, setBusy] = useState(false);
  const [testFailed, setTestFailed] = useState(false);

  const sendTest = async () => {
    if (phone.replace(/\D/g, '').length < 10) {
      toast.error('Enter the full phone number with country code');
      return;
    }
    setTestFailed(false);
    setBusy(true);
    try {
      const res = await api.post('/notifications/test-whatsapp', null, { params: { phone: phone.trim(), language } });
      const data = res.data as { success?: boolean; error?: string; status?: string };
      if (data.success) {
        toast.success('Test sent: WhatsApp accepted the message. Check the phone.');
      } else {
        setTestFailed(data.status !== 'SKIPPED');
        if (data.status === 'SKIPPED') toast.message(data.error || 'Not sent: WhatsApp is off');
        else toast.error(data.error || `Not sent (${data.status})`);
      }
    } catch (err) {
      setTestFailed(true);
      toast.error(errorMessage(err, 'Test send failed'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle className="text-base">WhatsApp test send</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4 max-w-xl">
          <p className="text-sm text-muted">
            Sends a sample booking confirmation through the outbox, like a real booking (through Zoft or n8n, as{' '}
            <code>WHATSAPP_PROVIDER</code> says). Nothing is sent while <code>WHATSAPP_ENABLED=false</code>.
          </p>
          <div className="grid gap-3 sm:grid-cols-2">
            <div className="space-y-1">
              <Label>Admin phone</Label>
              <Input value={phone} onChange={(e) => setPhone(e.target.value)} placeholder="91XXXXXXXXXX" />
            </div>
            <div className="space-y-1">
              <Label>Language</Label>
              <LanguageSelect value={language} onChange={(e) => setLanguage(e.target.value === 'ta' ? 'ta' : 'en')} />
            </div>
          </div>
          <AsyncButton onClick={sendTest} pending={busy} failed={testFailed}>Send test</AsyncButton>
        </CardContent>
      </Card>
      <PromoCampaignCard />
    </div>
  );
}

function PromoCampaignCard() {
  const empty = { title: '', offer: '', validFrom: '', validTo: '' };
  const [form, setForm] = useState(empty);
  const [recipients, setRecipients] = useState<number | null>(null);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [busy, setBusy] = useState(false);

  const ready = form.title.trim() && form.offer.trim() && form.validFrom && form.validTo;
  const post = (dryRun: boolean) => api.post('/campaigns/promo', { ...form, dryRun });

  const preview = async () => {
    if (!ready) { toast.error('Fill in the title, offer and both dates'); return; }
    setBusy(true);
    try {
      const res = await post(true);
      setRecipients(res.data.recipients);
      if (res.data.recipients === 0) toast.message('No guests have WhatsApp consent');
      else setConfirmOpen(true);
    } catch (err) {
      toast.error(errorMessage(err, 'Could not count recipients'));
    } finally {
      setBusy(false);
    }
  };

  const send = async () => {
    setBusy(true);
    try {
      const res = await post(false);
      setConfirmOpen(false);
      setForm(empty);
      toast.success(res.data.whatsappEnabled
        ? `Queued for ${res.data.recipients} guests. The worker sends them over the next few minutes.`
        : `Saved for ${res.data.recipients} guests but not sent: WhatsApp is off.`);
    } catch (err) {
      toast.error(errorMessage(err, 'Could not queue the promo'));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">Promo campaign</CardTitle>
      </CardHeader>
      <CardContent className="space-y-4 max-w-xl">
        <p className="text-sm text-muted">
          Sends the <code>promo_offer</code> template to every guest with WhatsApp consent who is not on do-not-disturb,
          in their language. A guest gets at most one promo in 12 hours.
        </p>
        <div className="space-y-1">
          <Label>Title</Label>
          <Input value={form.title} maxLength={60} onChange={(e) => setForm({ ...form, title: e.target.value })} placeholder="Monsoon weekdays" />
        </div>
        <div className="space-y-1">
          <Label>Offer</Label>
          <Input value={form.offer} maxLength={160} onChange={(e) => setForm({ ...form, offer: e.target.value })} placeholder="20% off day packages, Monday to Thursday" />
        </div>
        <div className="grid gap-3 sm:grid-cols-2">
          <div className="space-y-1">
            <Label>Valid from</Label>
            <Input type="date" value={form.validFrom} onChange={(e) => setForm({ ...form, validFrom: e.target.value })} />
          </div>
          <div className="space-y-1">
            <Label>Valid to</Label>
            <Input type="date" value={form.validTo} min={form.validFrom || undefined} onChange={(e) => setForm({ ...form, validTo: e.target.value })} />
          </div>
        </div>
        <AsyncButton onClick={preview} pending={busy}>Review and send</AsyncButton>
      </CardContent>
      <ConfirmDialog
        open={confirmOpen}
        title="Send this promo?"
        description={`"${form.title}" goes to ${recipients ?? 0} guests on WhatsApp. This cannot be recalled once sent.`}
        confirmLabel={`Send to ${recipients ?? 0} guests`}
        pending={busy}
        onOpenChange={setConfirmOpen}
        onConfirm={send}
      />
    </Card>
  );
}

function ResortInfoTab() {
  const [info, setInfo] = useState({
    name: 'SriNamo Farms Resort',
    gstin: '',
    address: '',
    phone: '',
    email: '',
    childFreeAge: '5',
  });
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [saveFailed, setSaveFailed] = useState(false);

  useEffect(() => {
    let dead = false;
    api.get('/settings/resort').then((res) => {
      if (dead) return;
      const row = res.data;
      setInfo({
        name: row.name || '',
        gstin: row.gstin || '',
        address: row.address || '',
        phone: row.phone || '',
        email: row.email || '',
        childFreeAge: String(row.childFreeAge ?? 5),
      });
    }).catch(() => {
      if (!dead) toast.error('Could not load resort info');
    }).finally(() => {
      if (!dead) setLoading(false);
    });
    return () => { dead = true; };
  }, []);

  const handleSave = async () => {
    setSaveFailed(false);
    setSaving(true);
    try {
      const res = await api.put('/settings/resort', { ...info, childFreeAge: Number(info.childFreeAge) || 0 });
      const row = res.data;
      setInfo({
        name: row.name || '',
        gstin: row.gstin || '',
        address: row.address || '',
        phone: row.phone || '',
        email: row.email || '',
        childFreeAge: String(row.childFreeAge ?? 5),
      });
      toast.success('Resort info saved');
    } catch (err) {
      setSaveFailed(true);
      toast.error(errorMessage(err, 'Could not save resort info'));
    } finally {
      setSaving(false);
    }
  };

  if (loading) return <Skeleton className="h-64" />;

  return (
    <Card>
      <CardHeader><CardTitle className="text-base">Resort Information</CardTitle></CardHeader>
      <CardContent className="space-y-4 max-w-xl">
        <div className="space-y-1">
          <Label>Resort Name</Label>
          <Input value={info.name} onChange={(e) => setInfo({ ...info, name: e.target.value })} />
        </div>
        <div className="space-y-1">
          <Label>GSTIN</Label>
          <Input value={info.gstin} onChange={(e) => setInfo({ ...info, gstin: e.target.value })} placeholder="22AAAAA0000A1Z5" />
        </div>
        <div className="space-y-1">
          <Label>Address</Label>
          <Textarea value={info.address} onChange={(e) => setInfo({ ...info, address: e.target.value })} />
        </div>
        <div className="grid grid-cols-2 gap-4">
          <div className="space-y-1">
            <Label>Phone</Label>
            <Input value={info.phone} onChange={(e) => setInfo({ ...info, phone: e.target.value })} />
          </div>
          <div className="space-y-1">
            <Label>Email</Label>
            <Input type="email" value={info.email} onChange={(e) => setInfo({ ...info, email: e.target.value })} />
          </div>
        </div>
        <div className="space-y-1">
          <Label>Children free below age</Label>
          <Input type="number" min={0} max={18} className="w-28" value={info.childFreeAge} onChange={(e) => setInfo({ ...info, childFreeAge: e.target.value })} />
          <p className="text-xs text-muted">Children younger than this are complimentary. From this age they pay the adult package rate.</p>
        </div>
        <AsyncButton onClick={handleSave} pending={saving} failed={saveFailed}>Save Changes</AsyncButton>
      </CardContent>
    </Card>
  );
}

const emptyPackage = { name: '', pricePerPerson: '', startsAt: '', endsAt: '', includes: '', sortOrder: '0', isActive: true };

function PackagesTab() {
  const { data: packages, isLoading } = usePackages(true);
  const save = useSavePackage();
  const remove = useDeletePackage();
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<DayPackage | null>(null);
  const [removing, setRemoving] = useState<DayPackage | null>(null);
  const [form, setForm] = useState(emptyPackage);

  const startCreate = () => {
    setEditing(null);
    setForm({ ...emptyPackage, sortOrder: String((packages?.length || 0) + 1) });
    setOpen(true);
  };

  const startEdit = (pkg: DayPackage) => {
    setEditing(pkg);
    setForm({
      name: pkg.name,
      pricePerPerson: String(pkg.pricePerPerson),
      startsAt: pkg.startsAt,
      endsAt: pkg.endsAt,
      includes: pkg.includes || '',
      sortOrder: String(pkg.sortOrder ?? 0),
      isActive: pkg.isActive,
    });
    setOpen(true);
  };

  const price = Number(form.pricePerPerson);
  const valid = form.name.trim() && form.startsAt.trim() && form.endsAt.trim() && price > 0;

  const submit = () => {
    save.mutate({
      id: editing?.id,
      name: form.name.trim(),
      pricePerPerson: price,
      startsAt: form.startsAt.trim(),
      endsAt: form.endsAt.trim(),
      includes: form.includes.trim(),
      sortOrder: Number(form.sortOrder) || 0,
      isActive: form.isActive,
    }, {
      onSuccess: () => { toast.success(editing ? 'Package updated' : 'Package added'); setOpen(false); },
      onError: (err) => toast.error(errorMessage(err, 'Could not save package')),
    });
  };

  const confirmRemove = () => {
    if (!removing) return;
    remove.mutate(removing.id, {
      onSuccess: (res) => {
        toast.success(res.hidden ? 'Package is on past bookings, so it was hidden instead of deleted' : 'Package deleted');
        setRemoving(null);
      },
      onError: (err) => toast.error(errorMessage(err, 'Could not remove package')),
    });
  };

  if (isLoading) return <Skeleton className="h-48" />;
  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between gap-4">
        <p className="text-sm text-muted">Price is per paying guest per day. A 2-day stay charges each paying guest twice.</p>
        <Button onClick={startCreate}><Plus className="h-4 w-4 mr-1" />Add package</Button>
      </div>
      <Card>
        <CardContent className="pt-4">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Package</TableHead>
                <TableHead>Price / person / day</TableHead>
                <TableHead>Includes</TableHead>
                <TableHead>Status</TableHead>
                <TableHead></TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {(packages || []).map((item) => (
                <TableRow key={item.id}>
                  <TableCell>
                    <div className="font-medium">{item.name}</div>
                    <div className="text-xs text-muted">{item.startsAt} – {item.endsAt}</div>
                  </TableCell>
                  <TableCell>{formatCurrency(Number(item.pricePerPerson))}</TableCell>
                  <TableCell className="text-sm text-muted max-w-md">{item.includes}</TableCell>
                  <TableCell>{item.isActive ? <Badge>Active</Badge> : <Badge variant="secondary">Hidden</Badge>}</TableCell>
                  <TableCell className="text-right space-x-2 whitespace-nowrap">
                    <Button size="sm" variant="outline" aria-label={`Edit ${item.name}`} onClick={() => startEdit(item)}><Pencil className="h-3.5 w-3.5" /></Button>
                    <Button size="sm" variant="outline" onClick={() => setRemoving(item)}>Remove</Button>
                  </TableCell>
                </TableRow>
              ))}
              {!packages?.length && (
                <TableRow>
                  <TableCell colSpan={5} className="text-center text-sm text-muted">No packages yet. Reception needs at least one to make a booking.</TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent>
          <DialogHeader><DialogTitle>{editing ? 'Edit package' : 'Add package'}</DialogTitle></DialogHeader>
          <div className="space-y-3">
            <div className="space-y-1">
              <Label>Name</Label>
              <Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} placeholder="10:00 to 17:00" />
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1">
                <Label>Starts</Label>
                <Input value={form.startsAt} onChange={(e) => setForm({ ...form, startsAt: e.target.value })} placeholder="10:00" />
              </div>
              <div className="space-y-1">
                <Label>Ends</Label>
                <Input value={form.endsAt} onChange={(e) => setForm({ ...form, endsAt: e.target.value })} placeholder="17:00" />
              </div>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1">
                <Label>Price per person per day (INR)</Label>
                <Input type="number" min={1} value={form.pricePerPerson} onChange={(e) => setForm({ ...form, pricePerPerson: e.target.value })} />
              </div>
              <div className="space-y-1">
                <Label>Order on booking screen</Label>
                <Input type="number" value={form.sortOrder} onChange={(e) => setForm({ ...form, sortOrder: e.target.value })} />
              </div>
            </div>
            <div className="space-y-1">
              <Label>Includes</Label>
              <Textarea value={form.includes} onChange={(e) => setForm({ ...form, includes: e.target.value })} placeholder="Lunch and hi-tea. All amenities except auditorium, cricket turf and steam bath." />
            </div>
            <div className="flex items-center justify-between">
              <Label>Offer to reception</Label>
              <Switch checked={form.isActive} onCheckedChange={(checked) => setForm({ ...form, isActive: checked })} />
            </div>
            {editing && Number(editing.pricePerPerson) !== price && price > 0 && (
              <p className="text-xs text-muted">The new price applies to new bookings. Existing bookings keep the price they were made at.</p>
            )}
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setOpen(false)}>Cancel</Button>
            <AsyncButton onClick={submit} pending={save.isPending} failed={save.isError} disabled={!valid}>Save</AsyncButton>
          </DialogFooter>
        </DialogContent>
      </Dialog>
      <ConfirmDialog
        open={!!removing}
        title={`Remove ${removing?.name ?? 'package'}?`}
        description="If any booking uses this package it is hidden instead, so old bills keep its name. Otherwise it is deleted."
        confirmLabel="Remove"
        pending={remove.isPending}
        onOpenChange={(value) => { if (!value) setRemoving(null); }}
        onConfirm={confirmRemove}
      />
    </div>
  );
}

function AmenitiesTab() {
  const { data: amenities, isLoading } = useAmenities(true);
  const save = useSaveAmenity();
  const disable = useDisableAmenity();
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<Amenity | null>(null);
  const blank = { name: '', description: '', price: '0', isActive: true, chargeType: 'FLAT', included: false, duration: '', stockPerDay: '' };
  const [form, setForm] = useState(blank);

  const startCreate = () => {
    setEditing(null);
    setForm(blank);
    setOpen(true);
  };

  const startEdit = (amenity: Amenity) => {
    setEditing(amenity);
    setForm({
      name: amenity.name,
      description: amenity.description || '',
      price: String(amenity.price ?? 0),
      isActive: amenity.isActive,
      chargeType: ['PER_PERSON', 'PER_DAY'].includes(amenity.chargeType || '') ? (amenity.chargeType as string) : 'FLAT',
      included: Boolean(amenity.included),
      duration: amenity.duration || '',
      stockPerDay: amenity.stockPerDay == null ? '' : String(amenity.stockPerDay),
    });
    setOpen(true);
  };

  const submit = () => {
    save.mutate({
      id: editing?.id,
      name: form.name.trim(),
      description: form.description.trim(),
      price: form.included ? 0 : (Number(form.price) || 0),
      isActive: form.isActive,
      chargeType: form.chargeType,
      included: form.included,
      duration: form.duration.trim(),
      stockPerDay: form.stockPerDay.trim() === '' ? null : Math.max(0, Math.floor(Number(form.stockPerDay) || 0)),
    }, {
      onSuccess: () => { toast.success(editing ? 'Amenity updated' : 'Amenity added'); setOpen(false); },
      onError: (err) => toast.error(errorMessage(err, 'Could not save amenity')),
    });
  };

  if (isLoading) return <Skeleton className="h-48" />;

  return (
    <div className="space-y-4">
      <div className="flex justify-end">
        <Button onClick={startCreate}><Plus className="h-4 w-4 mr-1" />Add amenity</Button>
      </div>
      <Card>
        <CardContent className="pt-4">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Name</TableHead>
                <TableHead>Price</TableHead>
                <TableHead>Status</TableHead>
                <TableHead></TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {(amenities || []).map((amenity) => (
                <TableRow key={amenity.id}>
                  <TableCell>
                    <div className="font-medium">{amenity.name}</div>
                    {amenity.description && <div className="text-xs text-muted">{amenity.description}</div>}
                    {(amenity.duration || amenity.stockPerDay != null) && (
                      <div className="text-xs text-muted">
                        {[amenity.duration, amenity.stockPerDay != null ? `${amenity.stockPerDay} per day in stock` : ''].filter(Boolean).join(' · ')}
                      </div>
                    )}
                  </TableCell>
                  <TableCell>
                    {amenity.included ? 'Included' : (
                      <>
                        {formatCurrency(Number(amenity.price) || 0)}
                        <span className="text-xs text-muted">{amenity.chargeType === 'PER_PERSON' ? ' / person' : amenity.chargeType === 'PER_DAY' ? ' / unit / day' : ''}</span>
                      </>
                    )}
                  </TableCell>
                  <TableCell>{amenity.isActive ? <Badge>Active</Badge> : <Badge variant="secondary">Hidden</Badge>}</TableCell>
                  <TableCell className="text-right space-x-2">
                    <Button size="sm" variant="outline" onClick={() => startEdit(amenity)}><Pencil className="h-3.5 w-3.5" /></Button>
                    {amenity.isActive && (
                      <Button size="sm" variant="outline" onClick={() => disable.mutate(amenity.id, { onSuccess: () => toast.success('Amenity hidden') })}>Hide</Button>
                    )}
                  </TableCell>
                </TableRow>
              ))}
              {!amenities?.length && (
                <TableRow>
                  <TableCell colSpan={4} className="text-center text-sm text-muted">No amenities yet. Add the extras reception can offer, such as an extra mattress or a bonfire.</TableCell>
                </TableRow>
              )}
            </TableBody>
          </Table>
        </CardContent>
      </Card>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent>
          <DialogHeader><DialogTitle>{editing ? 'Edit amenity' : 'Add amenity'}</DialogTitle></DialogHeader>
          <div className="space-y-3">
            <div className="space-y-1">
              <Label>Name</Label>
              <Input value={form.name} onChange={(e) => setForm({ ...form, name: e.target.value })} />
            </div>
            <div className="space-y-1">
              <Label>Description</Label>
              <Textarea value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
            </div>
            <div className="flex items-center justify-between">
              <Label>Included with day packages</Label>
              <Switch checked={form.included} onCheckedChange={(checked) => setForm({ ...form, included: checked, price: checked ? '0' : form.price })} />
            </div>
            {!form.included && (
              <>
                <div className="space-y-1">
                  <Label>Charge</Label>
                  <Select value={form.chargeType} onValueChange={(chargeType) => setForm({ ...form, chargeType })}>
                    <SelectTrigger><SelectValue /></SelectTrigger>
                    <SelectContent>
                      <SelectItem value="FLAT">Flat amount (per booking slot)</SelectItem>
                      <SelectItem value="PER_PERSON">Per person</SelectItem>
                      <SelectItem value="PER_DAY">Per unit per day (e.g. extra bed)</SelectItem>
                    </SelectContent>
                  </Select>
                </div>
                <div className="space-y-1">
                  <Label>{form.chargeType === 'PER_PERSON' ? 'Price per person (INR)' : form.chargeType === 'PER_DAY' ? 'Price per unit per day (INR)' : 'Price (INR)'}</Label>
                  <Input type="number" min={0} value={form.price} onChange={(e) => setForm({ ...form, price: e.target.value })} />
                </div>
              </>
            )}
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-1">
                <Label>Duration (optional)</Label>
                <Input value={form.duration} onChange={(e) => setForm({ ...form, duration: e.target.value })} placeholder="3 hours" />
              </div>
              <div className="space-y-1">
                <Label>Stock per day (optional)</Label>
                <Input type="number" min={0} value={form.stockPerDay} onChange={(e) => setForm({ ...form, stockPerDay: e.target.value })} placeholder="No limit" />
              </div>
            </div>
            <div className="flex items-center justify-between">
              <Label>Show to reception</Label>
              <Switch checked={form.isActive} onCheckedChange={(checked) => setForm({ ...form, isActive: checked })} />
            </div>
          </div>
          <DialogFooter>
            <Button variant="outline" onClick={() => setOpen(false)}>Cancel</Button>
            <AsyncButton onClick={submit} pending={save.isPending} failed={save.isError} disabled={!form.name.trim()}>Save</AsyncButton>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

export default function SettingsPage() {
  const { user } = useAuthStore();

  if (user?.role !== 'ADMIN') {
    return (
      <div className="flex flex-col items-center justify-center py-20">
        <ShieldAlert className="h-12 w-12 text-muted" />
        <p className="mt-4 text-lg text-muted">Admin access required</p>
        <Button variant="outline" className="mt-4" onClick={() => navigate('/dashboard')}>
          Go to Dashboard
        </Button>
      </div>
    );
  }

  return (
    <div className="p-4 sm:p-6 space-y-6">
      <PageHeader title="Settings" description="Rates, catalog, staff, and WhatsApp." />
      <Tabs defaultValue="room-types">
        <TabsList>
          <TabsTrigger value="room-types">Room Types</TabsTrigger>
          <TabsTrigger value="menu">Menu Items</TabsTrigger>
          <TabsTrigger value="activities">Activities</TabsTrigger>
          <TabsTrigger value="amenities">Amenities</TabsTrigger>
          <TabsTrigger value="packages">Day packages</TabsTrigger>
          <TabsTrigger value="staff">Staff</TabsTrigger>
          <TabsTrigger value="resort">Resort Info</TabsTrigger>
          <TabsTrigger value="whatsapp">WhatsApp</TabsTrigger>
        </TabsList>
        <TabsContent value="room-types" className="mt-4"><RoomTypesTab /></TabsContent>
        <TabsContent value="menu" className="mt-4"><MenuItemsTab /></TabsContent>
        <TabsContent value="activities" className="mt-4"><ActivitiesTab /></TabsContent>
        <TabsContent value="amenities" className="mt-4"><AmenitiesTab /></TabsContent>
        <TabsContent value="packages" className="mt-4"><PackagesTab /></TabsContent>
        <TabsContent value="staff" className="mt-4"><StaffTab /></TabsContent>
        <TabsContent value="resort" className="mt-4"><ResortInfoTab /></TabsContent>
        <TabsContent value="whatsapp" className="mt-4"><WhatsAppTab /></TabsContent>
      </Tabs>
    </div>
  );
}
