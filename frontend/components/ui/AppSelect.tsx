'use client';

import { useId, useState, type CSSProperties, type ReactNode } from 'react';
import { Check, ChevronDown, X } from 'lucide-react';
import { useUiText } from '@/lib/ui-text';
import { cn } from '@/lib/utils';
import { Button } from './button';
import {
  Command,
  CommandEmpty,
  CommandGroup,
  CommandInput,
  CommandItem,
  CommandList,
} from './command';
import { Label } from './label';
import { Popover, PopoverContent, PopoverTrigger } from './popover';
import {
  Select,
  SelectContent,
  SelectGroup,
  SelectItem,
  SelectLabel,
  SelectTrigger,
  SelectValue,
} from './select';

type Option = { value: string; label: string; disabled?: boolean };
type Item = string | Option | { group: string; items: (string | Option)[] };
const normalize = (item: string | Option): Option =>
  typeof item === 'string' ? { value: item, label: item } : item;

/** Shared shadcn select; searchable lists use the Command+Popover composition with keyboard filtering. */
export function AppSelect({
  label,
  description,
  placeholder,
  data,
  value,
  onChange,
  searchable,
  disabled,
  readOnly,
  allowDeselect: _allowDeselect,
  clearable,
  w,
  maw,
  style,
  className,
  renderOption,
  comboboxProps,
  checkIconPosition: _checkPosition,
  'aria-label': ariaLabel,
  required,
  error,
}: {
  label?: ReactNode;
  description?: ReactNode;
  placeholder?: string;
  data: Item[];
  value?: string | null;
  onChange?: (value: string | null) => void;
  searchable?: boolean;
  disabled?: boolean;
  readOnly?: boolean;
  allowDeselect?: boolean;
  clearable?: boolean;
  w?: string | number | { base: string | number; sm?: number };
  maw?: number;
  style?: CSSProperties;
  className?: string;
  renderOption?: (item: { option: Option; checked: boolean }) => ReactNode;
  comboboxProps?: { width?: number; position?: string; transitionProps?: unknown };
  checkIconPosition?: string;
  'aria-label'?: string;
  required?: boolean;
  error?: ReactNode;
}) {
  const t = useUiText();
  const id = useId();
  const [open, setOpen] = useState(false);
  const groups = data.map((item) =>
    typeof item === 'object' && 'group' in item
      ? { heading: item.group, options: item.items.map(normalize) }
      : { heading: undefined, options: [normalize(item as string | Option)] }
  );
  const selected = groups.flatMap((group) => group.options).find((item) => item.value === value);
  const styles = { width: typeof w === 'object' ? w.base : w, maxWidth: maw, ...style };
  const inputProps = {
    id,
    'aria-label': ariaLabel,
    'aria-invalid': !!error || undefined,
    'aria-describedby': description ? `${id}-description` : undefined,
    disabled: disabled || readOnly,
  };
  return (
    <div className={cn('nex-field', className)} style={styles}>
      {label && (
        <Label htmlFor={id} className="nex-field-label">
          {label}
          {required && (
            <span aria-hidden className="text-destructive">
              {' '}
              *
            </span>
          )}
        </Label>
      )}
      {description && (
        <div id={`${id}-description`} className="nex-field-description">
          {description}
        </div>
      )}
      <div className={cn('nex-select-control', clearable && value && 'nex-select-clearable')}>
        {searchable ? (
          <Popover open={open} onOpenChange={setOpen}>
            <PopoverTrigger asChild>
              <button
                {...inputProps}
                type="button"
                role="combobox"
                aria-expanded={open}
                className="nex-select-button"
              >
                <span>{selected?.label ?? placeholder ?? t('请选择')}</span>
                <ChevronDown size={15} />
              </button>
            </PopoverTrigger>
            <PopoverContent align="start" className="nex-combobox-content">
              <Command>
                <CommandInput
                  placeholder={t('搜索选项…')}
                  aria-label={
                    typeof label === 'string'
                      ? label.startsWith('搜索')
                        ? label
                        : t('搜索{label}', { label })
                      : t('搜索选项')
                  }
                />
                <CommandList>
                  <CommandEmpty>{t('没有匹配的选项')}</CommandEmpty>
                  {groups.map((group, index) => (
                    <CommandGroup key={group.heading ?? index} heading={group.heading}>
                      {group.options.map((item) => (
                        <CommandItem
                          key={item.value}
                          value={`${item.label} ${item.value}`}
                          disabled={item.disabled}
                          onSelect={() => {
                            onChange?.(item.value);
                            setOpen(false);
                          }}
                        >
                          {item.label}
                          {item.value === value && <Check className="ml-auto size-4" />}
                        </CommandItem>
                      ))}
                    </CommandGroup>
                  ))}
                </CommandList>
              </Command>
            </PopoverContent>
          </Popover>
        ) : (
          <Select
            value={value ?? ''}
            onValueChange={onChange}
            disabled={disabled || readOnly}
            required={required}
          >
            <SelectTrigger {...inputProps} className="nex-select-button">
              <SelectValue placeholder={placeholder ?? t('请选择')}>{selected?.label}</SelectValue>
            </SelectTrigger>
            <SelectContent
              position="popper"
              align={comboboxProps?.position?.endsWith('end') ? 'end' : 'start'}
              style={{ width: comboboxProps?.width }}
            >
              {groups.map((group, index) => (
                <SelectGroup key={group.heading ?? index}>
                  {group.heading && <SelectLabel>{group.heading}</SelectLabel>}
                  {group.options.map((item) => (
                    <SelectItem key={item.value} value={item.value} disabled={item.disabled}>
                      {renderOption
                        ? renderOption({ option: item, checked: item.value === value })
                        : item.label}
                    </SelectItem>
                  ))}
                </SelectGroup>
              ))}
            </SelectContent>
          </Select>
        )}
        {clearable && value && (
          <Button
            type="button"
            variant="ghost"
            size="icon"
            className="nex-select-clear"
            aria-label={t('清除{label}', {
              label: typeof label === 'string' ? label : (ariaLabel ?? t('已选项')),
            })}
            disabled={disabled || readOnly}
            onClick={() => {
              onChange?.(null);
              setOpen(false);
              document.getElementById(id)?.focus();
            }}
          >
            <X size={13} />
          </Button>
        )}
      </div>
      {error && (
        <div role="alert" className="nex-field-error">
          {error}
        </div>
      )}
    </div>
  );
}
