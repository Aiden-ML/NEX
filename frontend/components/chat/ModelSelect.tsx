'use client';

import { useState } from 'react';
import Link from 'next/link';
import { Building2, Check, ChevronDown, Pencil } from 'lucide-react';
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover';
import type { Service } from '@/lib/platform';
import { useUiText } from '@/lib/ui-text';
import { ProviderIcon } from '../settings/ModelProviderIcons';
import styles from './ModelSelect.module.css';

/** Compact single-line model picker matching the flat provider-icon style. */
export function ModelSelect({
  models,
  value,
  onChange,
}: {
  models: Service[];
  value: string | null;
  onChange: (id: string) => void;
}) {
  const t = useUiText();
  const [open, setOpen] = useState(false);
  const selected = models.find((item) => item.id === value);
  const enterpriseModels = models.filter((item) => item.kind === 'enterprise');
  const cloudModels = models.filter((item) => item.kind === 'cloud');

  const renderIcon = (item: Service) =>
    item.kind === 'enterprise' ? (
      <Building2 size={16} strokeWidth={1.7} />
    ) : (
      <ProviderIcon id={item.provider || 'custom'} size={16} />
    );

  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          type="button"
          className={styles.trigger}
          role="combobox"
          aria-expanded={open}
          aria-label={t('选择模型，当前{value0}', { value0: selected?.model ?? '未选择' })}
        >
          {selected && <span className={styles.triggerIcon}>{renderIcon(selected)}</span>}
          <span className={styles.triggerText}>{selected?.model ?? t('选择模型')}</span>
          <ChevronDown
            size={13}
            strokeWidth={1.75}
            className={styles.triggerChevron}
            data-open={open}
          />
        </button>
      </PopoverTrigger>
      <PopoverContent
        side="top"
        align="end"
        sideOffset={8}
        className={styles.dropdown}
        style={{ width: 312, padding: 0 }}
      >
        <div className={styles.list} role="listbox" aria-label={t('可用模型')}>
          {!models.length && <div className={styles.empty}>{t('尚未配置可用模型')}</div>}

          {enterpriseModels.length > 0 && (
            <div className={styles.group}>
              {enterpriseModels.map((item) => {
                const active = item.id === value;
                return (
                  <button
                    key={item.id}
                    type="button"
                    role="option"
                    aria-selected={active}
                    data-checked={active || undefined}
                    className={styles.option}
                    onClick={() => {
                      onChange(item.id);
                      setOpen(false);
                    }}
                  >
                    <span className={styles.optionIcon}>{renderIcon(item)}</span>
                    <span className={styles.optionName}>{item.model}</span>
                    {active ? (
                      <Check size={15} strokeWidth={2.1} className={styles.checkIcon} />
                    ) : (
                      <span className={styles.optionTag}>{t('企业')}</span>
                    )}
                  </button>
                );
              })}
            </div>
          )}

          {cloudModels.length > 0 && (
            <div className={styles.group}>
              <div className={styles.groupTitle}>{t('自定义模型')}</div>
              {cloudModels.map((item) => {
                const active = item.id === value;
                return (
                  <button
                    key={item.id}
                    type="button"
                    role="option"
                    aria-selected={active}
                    data-checked={active || undefined}
                    className={styles.option}
                    onClick={() => {
                      onChange(item.id);
                      setOpen(false);
                    }}
                  >
                    <span className={styles.optionIcon}>{renderIcon(item)}</span>
                    <span className={styles.optionName}>{item.model}</span>
                    {active && <Check size={15} strokeWidth={2.1} className={styles.checkIcon} />}
                  </button>
                );
              })}
            </div>
          )}
        </div>

        <div className={styles.footer}>
          <Link
            className={styles.settings}
            href="/settings/services"
            onClick={() => setOpen(false)}
          >
            <Pencil size={14} strokeWidth={1.7} />
            <span>{t('配置自定义模型')}</span>
          </Link>
        </div>
      </PopoverContent>
    </Popover>
  );
}
