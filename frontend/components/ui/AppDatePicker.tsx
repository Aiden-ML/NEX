'use client';

import { useId, useState } from 'react';
import { format, parseISO, isValid } from 'date-fns';
import { enUS, zhCN } from 'date-fns/locale';
import { CalendarDays } from 'lucide-react';
import { useUiLanguage, useUiText } from '@/lib/ui-text';
import { AppInput } from './AppField';
import { Calendar } from './calendar';
import { Label } from './label';
import { Popover, PopoverContent, PopoverTrigger } from './popover';

/** Local calendar dates stay strings: selecting a day never converts it through a UTC offset. */
export function AppDatePicker({
  label,
  placeholder = '选择日期',
  value,
  onChange,
  required,
  withTime = false,
}: {
  label: string;
  placeholder?: string;
  value?: string | null;
  onChange: (value: string | null) => void;
  required?: boolean;
  withTime?: boolean;
}) {
  const t = useUiText();
  const language = useUiLanguage();
  const id = useId();
  const [open, setOpen] = useState(false);
  const parsed = value ? parseISO(value.replace(' ', 'T')) : undefined;
  const selected = parsed && isValid(parsed) ? parsed : undefined;
  const time = selected ? format(selected, 'HH:mm') : '09:00';
  return (
    <div className="nex-field">
      <Label htmlFor={id} className="nex-field-label">
        {label}
        {required && (
          <span aria-hidden className="text-destructive">
            {' '}
            *
          </span>
        )}
      </Label>
      <div className="nex-date-time">
        <Popover open={open} onOpenChange={setOpen}>
          <PopoverTrigger asChild>
            <button
              id={id}
              type="button"
              className="nex-select-button"
              aria-label={label}
              aria-haspopup="dialog"
            >
              <span>
                {selected
                  ? format(selected, language === 'en' ? 'MMM d, yyyy' : 'yyyy年M月d日', {
                      locale: language === 'en' ? enUS : zhCN,
                    })
                  : t(placeholder)}
              </span>
              <CalendarDays size={16} />
            </button>
          </PopoverTrigger>
          <PopoverContent align="start" className="nex-calendar-content">
            <Calendar
              mode="single"
              locale={language === 'en' ? enUS : zhCN}
              weekStartsOn={1}
              selected={selected}
              defaultMonth={selected}
              onSelect={(date) => {
                if (date) {
                  onChange(`${format(date, 'yyyy-MM-dd')}${withTime ? ` ${time}:00` : ''}`);
                  setOpen(false);
                }
              }}
            />
          </PopoverContent>
        </Popover>
        {withTime && (
          <AppInput
            type="time"
            aria-label={t('{label}的时刻', { label })}
            required={required}
            value={time}
            onChange={(event) => {
              if (selected && event.currentTarget.value) {
                onChange(`${format(selected, 'yyyy-MM-dd')} ${event.currentTarget.value}:00`);
              }
            }}
          />
        )}
      </div>
    </div>
  );
}

/** Date/time fields share the same localized shadcn calendar as automation schedules. */
export function AppDateTimePicker(
  props: Omit<Parameters<typeof AppDatePicker>[0], 'withTime'> & { valueFormat?: string }
) {
  const { valueFormat: _format, ...field } = props;
  return <AppDatePicker {...field} withTime />;
}
