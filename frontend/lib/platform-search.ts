import { personalFilePath } from './personal-space';
import { canViewResource, type PlatformState } from './platform';

export type SearchKind = '对话' | '消息' | '知识库' | '文件' | '能力与频道';
export type SearchSort = 'relevance' | 'name' | 'activity';
export type SearchScope = 'all' | 'enterprise' | 'personal';

export type SearchResult = {
  id: string;
  kind: SearchKind;
  title: string;
  detail?: string;
  href: string;
  pinned?: boolean;
  scope?: 'enterprise' | 'personal';
  activity?: number;
  score?: number;
};

type Candidate = SearchResult & { text?: string };

function normalize(value: string): string {
  return value.normalize('NFKC').toLocaleLowerCase().replace(/\s+/g, '');
}

function matchScore(candidate: Candidate, token: string): number {
  const title = normalize(candidate.title);
  if (candidate.kind === '消息') {
    const details = normalize(
      `${candidate.title} ${candidate.detail ?? ''} ${candidate.text ?? ''}`
    );
    return details.includes(token) ? 1.5 : 0;
  }
  if (title === token) {
    return 6;
  }
  if (title.startsWith(token)) {
    return 5;
  }
  if (title.includes(token)) {
    return 4;
  }
  const details = normalize(`${candidate.detail ?? ''} ${candidate.text ?? ''}`);
  if (details.includes(token)) {
    return candidate.kind === '对话' ? 2.5 : 2;
  }
  let start = 0;
  for (const character of token) {
    const match = title.indexOf(character, start);
    if (match < 0 || match - start > 5) {
      return 0;
    }
    start = match + 1;
  }
  return 1;
}

/** Rank accessible local content. Optional translation changes static detail labels only, preserving names and message text. */
export function searchPlatform(
  state: PlatformState,
  query: string,
  options?: {
    sort?: SearchSort;
    scope?: SearchScope;
    onlyPinned?: boolean;
    translate?: (text: string) => string;
  }
): SearchResult[] {
  const tokens = query.trim().split(/\s+/).map(normalize).filter(Boolean);
  const sort = options?.sort ?? 'relevance';
  const scopeFilter = options?.scope ?? 'all';
  const onlyPinned = Boolean(options?.onlyPinned);
  const translate = options?.translate ?? ((text: string) => text);

  const allowedKnowledge = state.resources.filter(
    (item) => item.section === 'knowledge' && canViewResource(state, item)
  );
  const allowedCapabilities = state.resources.filter(
    (item) =>
      (item.section === 'skills' || item.section === 'tools' || item.section === 'databases') &&
      canViewResource(state, item)
  );

  const candidates: Candidate[] = [
    ...state.chats
      .filter((chat) => !chat.archived)
      .map((chat, idx): Candidate => {
        const groupName = state.groups.find((group) => group.id === chat.groupId)?.name;
        const lastMsg = chat.messages.at(-1)?.content;
        return {
          id: `chat:${chat.id}`,
          kind: '对话',
          title: chat.name,
          detail: [
            groupName,
            lastMsg ? lastMsg.slice(0, 52) : `${chat.messages.length} ${translate('条消息')}`,
          ]
            .filter(Boolean)
            .join(' · '),
          href: `/chat/${encodeURIComponent(chat.id)}`,
          text: chat.messages.map((message) => message.content).join('\n'),
          pinned: Boolean(chat.pinned),
          scope: 'personal',
          activity: chat.messages.length * 10 + Math.max(0, 50 - idx),
        };
      }),
    ...state.chats
      .filter((chat) => !chat.archived)
      .flatMap((chat) =>
        chat.messages.map((message, idx): Candidate => ({
          id: `msg:${chat.id}:${message.id}`,
          kind: '消息',
          title: message.content.slice(0, 64),
          detail: `${chat.name} · ${message.author} · ${message.time}`,
          href: `/chat/${encodeURIComponent(chat.id)}`,
          text: `${chat.name} ${message.author} ${message.content}`,
          pinned: Boolean(chat.pinned),
          scope: 'personal',
          activity: idx + 1,
        }))
      ),
    ...allowedKnowledge.map((item): Candidate => ({
      id: `kb:${item.id}`,
      kind: '知识库',
      title: item.name,
      detail: `${translate(item.scope === 'enterprise' ? '企业知识库' : '个人知识库')} · ${item.description}`,
      text: `${item.tags.join(' ')} ${item.description}`,
      href: `/workspace/knowledge?resource=${encodeURIComponent(item.id)}`,
      scope: item.scope,
      activity: item.files.length * 5,
    })),
    ...state.personalFiles
      .filter((entry) => !entry.trashed && entry.kind === 'file')
      .map((file): Candidate => ({
        id: `pfile:${file.id}`,
        kind: '文件',
        title: file.name,
        detail: `${translate('个人空间')} / ${personalFilePath(state.personalFiles, file.id)}`,
        href: `/workspace/knowledge?personalFile=${encodeURIComponent(file.id)}`,
        scope: 'personal',
        activity: 3,
      })),
    ...allowedKnowledge.flatMap((item) =>
      item.files.map((file): Candidate => ({
        id: `kfile:${item.id}:${file.id}`,
        kind: '文件',
        title: file.name,
        detail: `${item.name}（${translate(item.scope === 'enterprise' ? '企业' : '个人')}）`,
        href: `/workspace/knowledge?${new URLSearchParams({ resource: item.id, file: file.id })}`,
        scope: item.scope,
        activity: 2,
      }))
    ),
    ...allowedCapabilities.map((item): Candidate => ({
      id: `cap:${item.id}`,
      kind: '能力与频道',
      title: item.name,
      detail: `${item.kind} · ${item.description}`,
      text: item.tags.join(' '),
      href: `/workspace/${item.section}`,
      scope: item.scope,
      activity: 2,
    })),
    ...state.channels.map((channel): Candidate => ({
      id: `chan:${channel.id}`,
      kind: '能力与频道',
      title: channel.name,
      detail: `${translate('频道')} · ${channel.messages.at(-1)?.content ?? `${channel.members.length} ${translate('位成员')}`}`,
      text: channel.messages.map((m) => m.content).join('\n'),
      href: '/channels',
      scope: 'enterprise',
      activity: channel.messages.length * 4,
    })),
  ];

  const filtered = candidates
    .filter((candidate) => {
      if (onlyPinned && !candidate.pinned) {
        return false;
      }
      if (scopeFilter !== 'all' && candidate.scope !== scopeFilter) {
        return false;
      }
      return true;
    })
    .flatMap((candidate) => {
      if (!tokens.length) {
        return [{ candidate, score: (candidate.pinned ? 10 : 0) + (candidate.activity ?? 0) }];
      }
      const scores = tokens.map((token) => matchScore(candidate, token));
      return scores.includes(0)
        ? []
        : [
            {
              candidate,
              score: scores.reduce((total, score) => total + score, 0) + (candidate.pinned ? 1 : 0),
            },
          ];
    });

  filtered.sort((left, right) => {
    if (sort === 'name') {
      return left.candidate.title.localeCompare(right.candidate.title, 'zh-CN');
    }
    if (sort === 'activity') {
      return (right.candidate.activity ?? 0) - (left.candidate.activity ?? 0);
    }
    if (right.score !== left.score) {
      return right.score - left.score;
    }
    return (right.candidate.activity ?? 0) - (left.candidate.activity ?? 0);
  });

  return filtered.map(({ candidate, score }) => ({
    id: candidate.id,
    kind: candidate.kind,
    title: candidate.title,
    detail: candidate.detail,
    href: candidate.href,
    pinned: candidate.pinned,
    scope: candidate.scope,
    activity: candidate.activity,
    score,
  }));
}
