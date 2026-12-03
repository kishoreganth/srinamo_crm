import { forwardRef, type SelectHTMLAttributes } from 'react';

// WhatsApp template language. Must match backend app/services/templates.py LANGUAGES.
export const WHATSAPP_LANGUAGES = [
  { value: 'en', label: 'English' },
  { value: 'ta', label: 'தமிழ் (Tamil)' },
] as const;

export type WhatsAppLanguage = (typeof WHATSAPP_LANGUAGES)[number]['value'];

export const LanguageSelect = forwardRef<HTMLSelectElement, SelectHTMLAttributes<HTMLSelectElement>>(
  ({ className, ...props }, ref) => (
    <select
      ref={ref}
      aria-label="WhatsApp language"
      className={`w-full rounded-md border border-line bg-surface px-3 py-2 text-sm text-ink ${className ?? ''}`}
      {...props}
    >
      {WHATSAPP_LANGUAGES.map((lang) => (
        <option key={lang.value} value={lang.value}>{lang.label}</option>
      ))}
    </select>
  ),
);
LanguageSelect.displayName = 'LanguageSelect';
