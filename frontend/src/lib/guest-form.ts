import { z } from 'zod';
import type { IdType } from '@/types';

const ID_TYPES: IdType[] = ['AADHAAR', 'PAN', 'PASSPORT', 'DRIVING_LICENSE', 'VOTER_ID'];

export function asIdType(value?: string): IdType | undefined {
  return ID_TYPES.find((item) => item === value);
}

export const guestPhoneSchema = z
  .string()
  .min(1, 'Enter the phone number')
  .regex(/^\+\d{8,15}$/, 'Phone number is too short. Enter the full number (10 digits for India).');

export const guestEmailSchema = z
  .string()
  .optional()
  .transform((value) => (value ?? '').trim())
  .refine((value) => value === '' || /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value), 'Enter a valid email');
