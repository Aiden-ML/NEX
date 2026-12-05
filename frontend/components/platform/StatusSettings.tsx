'use client';

import { useState } from 'react';
import { X } from 'lucide-react';
import { AppActionIcon, AppButton } from '@/components/ui/AppButton';
import { AppInput } from '@/components/ui/AppField';
import { AppModal } from '@/components/ui/AppModal';
import { useUiText } from '@/lib/ui-text';
import { usePlatform } from './PlatformProvider';
import styles from './StatusSettings.module.css';

const presenceOptions = ['在线', '忙碌', '离开', '勿扰'];

/** Mount when opened so every visit starts from the saved profile. Only Save writes local state. */
export function StatusSettings({ onClose }: { onClose: () => void }) {
  const t = useUiText();
  const {
    state: { profile },
    update,
  } = usePlatform();
  const [presence, setPresence] = useState(profile.status);
  const [message, setMessage] = useState(profile.statusMessage);
  const options = presenceOptions.includes(profile.status)
    ? presenceOptions
    : [...presenceOptions, profile.status];
  return (
    <AppModal opened onClose={onClose} title={t('设置状态')} size={400}>
      <form
        className={styles.form}
        onSubmit={async (event) => {
          event.preventDefault();
          if (
            await update((current) => ({
              ...current,
              profile: { ...current.profile, status: presence, statusMessage: message.trim() },
            }))
          ) {
            onClose();
          }
        }}
      >
        <AppInput
          aria-label={t('自定义状态')}
          placeholder={t('写下你的状态，比如：专注中，稍后回复')}
          maxLength={80}
          autoFocus
          autoComplete="off"
          value={message}
          onChange={(event) => setMessage(event.currentTarget.value)}
          rightSection={
            message ? (
              <AppActionIcon
                size={24}
                variant="subtle"
                aria-label={t('清空状态文案')}
                onClick={() => setMessage('')}
              >
                <X size={14} />
              </AppActionIcon>
            ) : undefined
          }
        />
        <fieldset className={styles.presence}>
          <legend className={styles.srOnly}>{t('在线状态')}</legend>
          {options.map((option) => (
            <label key={t(option)} className={styles.option} data-checked={presence === option}>
              <input
                type="radio"
                name="presence"
                value={t(option)}
                checked={presence === option}
                onChange={() => setPresence(option)}
              />
              <span className={styles.dot} data-status={t(option)} aria-hidden />
              {t(option)}
            </label>
          ))}
        </fieldset>
        <div className={styles.footer}>
          <AppButton variant="subtle" onClick={onClose}>
            {t('取消')}
          </AppButton>
          <AppButton type="submit">{t('保存')}</AppButton>
        </div>
      </form>
    </AppModal>
  );
}
