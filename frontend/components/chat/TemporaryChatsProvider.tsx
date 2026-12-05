'use client';

import { createContext, useContext, useState, type ReactNode } from 'react';
import type { ChatDraft } from '@/lib/chat-references';
import type { PlatformState } from '@/lib/platform';

type SourceMessages = PlatformState['chats'][number]['messages'];
type TemporaryDiscussion = {
  instanceId: string | null;
  opened: boolean;
  context: SourceMessages | null;
  branchLabel: string | null;
  messages: (ChatDraft & { id: string })[];
  draft: ChatDraft;
  modelId: string | null;
  handoff: ChatDraft | null;
};

const emptyDiscussion: TemporaryDiscussion = {
  instanceId: null,
  opened: false,
  context: null,
  branchLabel: null,
  messages: [],
  draft: { input: '', references: [] },
  modelId: null,
  handoff: null,
};

type TemporaryChatsStore = {
  discussions: ReadonlyMap<string | null, TemporaryDiscussion>;
  updateDiscussion: (
    chatId: string | null,
    change: (current: TemporaryDiscussion) => TemporaryDiscussion
  ) => void;
  attachDraftDiscussion: (chatId: string, messages: SourceMessages) => void;
};
const TemporaryChatsContext = createContext<TemporaryChatsStore | null>(null);

/** Own one in-memory discussion per main chat across route changes in the current browser tab. */
export function TemporaryChatsProvider({ children }: { children: ReactNode }) {
  const [discussions, setDiscussions] = useState<TemporaryChatsStore['discussions']>(
    () => new Map()
  );

  const updateDiscussion: TemporaryChatsStore['updateDiscussion'] = (chatId, change) => {
    setDiscussions((current) => {
      const previous = current.get(chatId) ?? emptyDiscussion;
      const discussion = change(previous);
      if (discussion === previous) {
        return current;
      }
      const next = new Map(current);
      next.set(chatId, discussion);
      return next;
    });
  };
  const attachDraftDiscussion: TemporaryChatsStore['attachDraftDiscussion'] = (
    chatId,
    messages
  ) => {
    setDiscussions((current) => {
      const draft = current.get(null);
      if (!draft) {
        return current;
      }
      const next = new Map(current);
      next.set(chatId, { ...draft, context: messages });
      next.delete(null);
      return next;
    });
  };

  return (
    <TemporaryChatsContext.Provider
      value={{ discussions, updateDiscussion, attachDraftDiscussion }}
    >
      {children}
    </TemporaryChatsContext.Provider>
  );
}

/** Mutations target the supplied main chat. A null ID is reserved for the unsaved home draft. */
export function useTemporaryDiscussion(chatId: string | null) {
  const store = useContext(TemporaryChatsContext);
  if (!store) {
    throw new Error('TemporaryChatsProvider is required');
  }
  return {
    discussion: store.discussions.get(chatId) ?? emptyDiscussion,
    updateDiscussion: (change: (current: TemporaryDiscussion) => TemporaryDiscussion) =>
      store.updateDiscussion(chatId, change),
    attachDraftDiscussion: store.attachDraftDiscussion,
  };
}
