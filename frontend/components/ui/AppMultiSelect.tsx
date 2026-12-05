'use client';

import { useId, useState, type ReactNode } from 'react';
import { Check, ChevronDown, X } from 'lucide-react';
import { useUiText } from '@/lib/ui-text';
import { AppBadge } from './AppBadge';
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

/** Shadcn multi-select keeps selections visible and uses boolean membership without losing unavailable saved IDs. */
export function AppMultiSelect({
  label,
  description,
  placeholder = '请选择',
  data,
  value,
  onChange,
  maxValues,
  disabled,
  readOnly,
  required,
  searchable: _searchable,
  clearable,
}: {
  label?: ReactNode;
  description?: ReactNode;
  placeholder?: string;
  data: (string | { value: string; label: string; disabled?: boolean })[];
  value: string[];
  onChange: (value: string[]) => void;
  maxValues?: number;
  disabled?: boolean;
  readOnly?: boolean;
  required?: boolean;
  searchable?: boolean;
  clearable?: boolean;
}) {
  const t = useUiText();
  const id = useId();
  const [open, setOpen] = useState(false);
  const items = data.map((item) =>
    typeof item === 'string' ? { value: item, label: item } : item
  );
  return (
    <div className="nex-field">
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
      <Popover open={open} onOpenChange={setOpen}>
        <PopoverTrigger asChild>
          <button
            type="button"
            id={id}
            role="combobox"
            aria-expanded={open}
            aria-describedby={description ? `${id}-description` : undefined}
            className="nex-select-button nex-multiselect"
            disabled={disabled || readOnly}
          >
            <span>
              {value.length ? (
                readOnly ? (
                  value
                    .map((key) => items.find((item) => item.value === key)?.label ?? key)
                    .join('、')
                ) : (
                  t('已选择 {count} 项', { count: value.length })
                )
              ) : (
                <span className="text-muted-foreground">{t(placeholder)}</span>
              )}
            </span>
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
              <CommandGroup>
                {items.map((item) => {
                  const selected = value.includes(item.value);
                  return (
                    <CommandItem
                      key={item.value}
                      value={`${item.label} ${item.value}`}
                      disabled={
                        item.disabled || (!selected && !!maxValues && value.length >= maxValues)
                      }
                      onSelect={() => {
                        onChange(
                          selected
                            ? value.filter((key) => key !== item.value)
                            : [...value, item.value]
                        );
                        if (maxValues === 1) {
                          setOpen(false);
                        }
                      }}
                    >
                      <span className="nex-option-check" data-checked={selected}>
                        {selected && <Check size={12} />}
                      </span>
                      {item.label}
                    </CommandItem>
                  );
                })}
              </CommandGroup>
            </CommandList>
          </Command>
        </PopoverContent>
      </Popover>
      {!readOnly && !disabled && value.length > 0 && (
        <div className="nex-selection-tools">
          {value.map((key) => (
            <button
              key={key}
              type="button"
              onClick={() => onChange(value.filter((item) => item !== key))}
              aria-label={t('移除{label}', {
                label: String(items.find((item) => item.value === key)?.label ?? key),
              })}
            >
              <X size={12} />
              {items.find((item) => item.value === key)?.label ?? key}
            </button>
          ))}
          {clearable && (
            <button type="button" onClick={() => onChange([])}>
              {t('清空')}
            </button>
          )}
        </div>
      )}
    </div>
  );
}

/** Editable tags use the same shadcn input surface; Enter/comma commits and empty Backspace removes the last tag. */
export function AppTagsInput({
  label,
  placeholder,
  value,
  onChange,
  readOnly,
}: {
  label?: ReactNode;
  placeholder?: string;
  value: string[];
  onChange: (value: string[]) => void;
  readOnly?: boolean;
}) {
  const t = useUiText();
  const id = useId();
  const [draft, setDraft] = useState('');
  const commit = () => {
    const tag = draft.trim();
    if (tag && !value.includes(tag)) {
      onChange([...value, tag]);
    }
    setDraft('');
  };
  return (
    <div className="nex-field">
      {label && (
        <Label htmlFor={id} className="nex-field-label">
          {label}
        </Label>
      )}
      <div className="nex-tags-input">
        {value.map((tag) => (
          <AppBadge key={tag}>
            {tag}
            {!readOnly && (
              <button
                type="button"
                aria-label={t('移除标签{tag}', { tag })}
                onClick={() => onChange(value.filter((item) => item !== tag))}
              >
                <X size={12} />
              </button>
            )}
          </AppBadge>
        ))}
        {!readOnly && (
          <input
            id={id}
            value={draft}
            placeholder={placeholder}
            onChange={(event) => setDraft(event.currentTarget.value)}
            onBlur={commit}
            onKeyDown={(event) => {
              if (event.nativeEvent.isComposing) {
                return;
              }
              if (['Enter', ',', '，'].includes(event.key)) {
                event.preventDefault();
                commit();
              } else if (event.key === 'Backspace' && !draft) {
                onChange(value.slice(0, -1));
              }
            }}
          />
        )}
      </div>
    </div>
  );
}
