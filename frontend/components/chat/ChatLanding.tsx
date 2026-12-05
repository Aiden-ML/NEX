'use client';

import type { ReactNode } from 'react';
import { usePlatform } from '../platform/PlatformProvider';
import styles from './ChatLanding.module.css';

/** Keep the new-conversation canvas focused on the personal greeting and the existing composer. */
export function ChatLanding({ greeting, composer }: { greeting: string; composer: ReactNode }) {
  const { state } = usePlatform();
  return (
    <div className={styles.landing}>
      <h1 className={styles.greeting}>
        {greeting}，{state.profile.name}
      </h1>
      <div className={styles.composerStage}>{composer}</div>
    </div>
  );
}
