'use client';

import type { ReactNode } from 'react';
import { toast } from 'sonner';

/** Preserve notification actions and severity; callers supply localized action labels. */
export const notifications = {
  dismiss: toast.dismiss,
  show({
    title,
    message,
    color,
    autoClose,
    onClick,
    actionLabel = '查看详情',
    onClose,
  }: {
    title?: ReactNode;
    message: ReactNode;
    color?: string;
    autoClose?: number | false;
    onClick?: () => void;
    actionLabel?: string;
    onClose?: () => void;
  }) {
    const show = color === 'red' ? toast.error : color === 'orange' ? toast.warning : toast;
    return show(
      onClick ? (
        <button type="button" onClick={onClick} className="cursor-pointer text-left">
          {title ?? message}
        </button>
      ) : (
        (title ?? message)
      ),
      {
        description: title ? message : undefined,
        duration: autoClose === false ? Infinity : (autoClose ?? 5000),
        action: onClick ? { label: actionLabel, onClick } : undefined,
        onDismiss: onClose,
        onAutoClose: onClose,
      }
    );
  },
};
