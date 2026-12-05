'use client';

import { useEffect, useId, useRef, useState, type ClipboardEvent, type KeyboardEvent } from 'react';
import {
  ArrowUp,
  AtSign,
  Check,
  FileText,
  Globe,
  HardDrive,
  Layers,
  Paperclip,
  Plus,
  Search,
  Terminal,
  X,
} from 'lucide-react';
import { AppBadge as Badge } from '@/components/ui/AppBadge';
import { AppActionIcon as ActionIcon, AppButton as Button } from '@/components/ui/AppButton';
import { AppTextarea as Textarea, AppInput as TextInput } from '@/components/ui/AppField';
import { Group, Text, UnstyledButton } from '@/components/ui/AppLayout';
import { AppMenu as Menu } from '@/components/ui/AppMenu';
import { FileButton } from '@/components/ui/AppSurface';
import { Popover, PopoverAnchor, PopoverContent } from '@/components/ui/popover';
import { describeBackendError } from '@/lib/backend';
import {
  composerToken,
  referenceUrl,
  removeComposerToken,
  type ChatReference,
  type ComposerToken,
} from '@/lib/chat-references';
import { readLocalSpaceFile, useLocalSpace } from '@/lib/local-space';
import { notifications } from '@/lib/notifications';
import { personalFilePath } from '@/lib/personal-space';
import { canViewResource, type Service } from '@/lib/platform';
import { useUiText } from '@/lib/ui-text';
import { useFiles } from '@/lib/use-files';
import { usePlatform } from '../platform/PlatformProvider';
import {
  type PickerOption,
  referenceGroups,
  commandGroups,
  longTaskCommands,
  businessCapabilityCommands,
  connectedReferenceGroups,
} from './composerPickerData';
import { ExecutionPermissionSelect } from './ExecutionPermissionSelect';
import { ModelSelect } from './ModelSelect';
import classes from '../platform/platform.module.css';
import composerStyles from '../ui/ComposerControls.module.css';

type ConnectedComposer = {
  model: string | null;
  models?: { id: string; name: string; model: string }[];
  canSend: boolean;
  sending: boolean;
  allowSendWhileBusy?: boolean;
  attachments: ChatReference[];
  skills?: { id: string; name: string; description: string; scope?: string }[];
  mcps?: { id: string; name: string; description: string; scope?: string }[];
  subagents?: { id: string; name: string; description: string; scope?: string }[];
  stageFiles: (files: File[]) => ChatReference[];
  searchDocuments: (
    query: string,
    afterKey?: string
  ) => Promise<{ items: ChatReference[]; next: string | null }>;
};
type Picker = {
  kind: 'references' | 'commands';
  category: string;
  query: string;
  active: number;
  token?: ComposerToken;
};

type Props = {
  chatId?: string;
  input: string;
  references: ChatReference[];
  onDraftChange: (input: string, references: ChatReference[]) => void;
  onSend: () => void;
  models: Service[];
  modelConnectionId: string | null;
  onModelChange: (id: string) => void;
  connected?: ConnectedComposer;
};

/** Compose a turn from preview assets or server-authorized document and attachment IDs. */
export function ChatComposer({
  chatId,
  input,
  references,
  onDraftChange,
  onSend,
  models,
  modelConnectionId,
  onModelChange,
  connected,
}: Props) {
  const t = useUiText();
  const { state } = usePlatform();
  const { saveFile } = useFiles();
  const localSpace = useLocalSpace();
  const [picker, setPicker] = useState<Picker | null>(null);
  const [webOpen, setWebOpen] = useState(false);
  const [webAddress, setWebAddress] = useState('');
  const [webError, setWebError] = useState('');
  const [busy, setBusy] = useState(false);
  const [documents, setDocuments] = useState<ChatReference[]>([]);
  const [documentCursor, setDocumentCursor] = useState<string | null>(null);
  const [requestedCursor, setRequestedCursor] = useState<string>();
  const [documentLoading, setDocumentLoading] = useState(false);
  const [documentError, setDocumentError] = useState('');
  const [searchAttempt, setSearchAttempt] = useState(0);
  const textarea = useRef<HTMLTextAreaElement>(null);
  const searchField = useRef<HTMLInputElement>(null);
  const urlField = useRef<HTMLInputElement>(null);
  const fileReset = useRef<() => void>(null);
  const uploading = useRef(false);
  const latestDraft = useRef({ input, references });
  const listId = useId();
  const query = picker?.kind === 'references' ? picker.query.trim() : null;
  const searchDocuments = connected?.searchDocuments;
  const showDocuments = Boolean(picker && picker.category !== 'attachments');
  useEffect(() => {
    if (!searchDocuments || query === null || !showDocuments) {
      return;
    }
    let active = true;
    setDocumentLoading(true);
    setDocumentError('');
    if (!requestedCursor) {
      setDocuments([]);
      setDocumentCursor(null);
    }
    const timer = setTimeout(() => {
      void searchDocuments(query, requestedCursor)
        .then(({ items, next }) => {
          if (active) {
            setDocuments((current) => (requestedCursor ? [...current, ...items] : items));
            setDocumentCursor(next);
          }
        })
        .catch((error: unknown) => {
          if (active) {
            setDocumentError(describeBackendError(error));
          }
        })
        .finally(() => {
          if (active) {
            setDocumentLoading(false);
          }
        });
    }, 180);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [query, requestedCursor, searchAttempt, searchDocuments, showDocuments]);
  useEffect(() => {
    latestDraft.current = { input, references };
  }, [input, references]);
  const availableReferenceGroups = connected ? connectedReferenceGroups : referenceGroups;
  const referenceOptions: Record<string, PickerOption[]> = connected
    ? {
        documents: documents.map((item) => ({ ...item, description: t('企业已发布文档') })),
        attachments: connected.attachments.map((item) => ({
          ...item,
          description: t('当前会话附件'),
        })),
        skill: (connected.skills ?? []).map(({ id, name, description, scope }) => ({
          id,
          name,
          description,
          scope,
          kind: 'Skill',
          syntax: `/skill:${name}`,
        })),
        mcp: (connected.mcps ?? []).map((item) => ({
          ...item,
          kind: 'MCP',
          syntax: `/mcp:${item.name}`,
        })),
        subagent: (connected.subagents ?? []).map((item) => ({
          ...item,
          kind: 'Subagent',
          syntax: `/subagent:${item.name}`,
        })),
      }
    : {
        files: [
          ...state.personalFiles
            .filter((file) => file.kind === 'file' && !file.trashed)
            .map((file) => ({
              id: file.id,
              name: personalFilePath(state.personalFiles, file.id),
              kind: '个人文件',
              description: t('云端个人空间（直接引用）'),
              scope: t('云端'),
            })),
          ...localSpace.entries
            .filter((entry) => entry.kind === 'file')
            .map((entry) => ({
              id: `local:${entry.path}`,
              name: entry.path,
              kind: '个人文件',
              description: t('本地绑定目录「{value0}」（选择后自动上传引用）', {
                value0: localSpace.folderName,
              }),
              scope: t('本地'),
              localPath: entry.path,
            })),
        ],
        knowledge: state.resources
          .filter((item) => item.section === 'knowledge' && canViewResource(state, item))
          .map((item) => ({
            id: item.id,
            name: item.name,
            kind: '知识库',
            description: item.description || t('{value0} 份文档', { value0: item.files.length }),
            scope: item.scope === 'enterprise' ? t('企业') : t('个人'),
          })),
        databases: state.resources
          .filter((item) => item.section === 'databases' && canViewResource(state, item))
          .map((item) => ({
            id: item.id,
            name: item.name,
            kind: '数据库',
            description: item.description || item.endpoint,
            scope: item.scope === 'enterprise' ? t('企业') : t('个人'),
          })),
        chats: state.chats
          .filter((item) => !item.archived && item.id !== chatId)
          .map((item) => ({
            id: item.id,
            name: item.name,
            kind: '对话',
            description: t('{value0} 条历史消息', { value0: item.messages.length }),
          })),
        longtask: longTaskCommands,
        business: businessCapabilityCommands,
        mcp: state.resources
          .filter((item) => item.section === 'tools')
          .map((item) => ({
            id: item.id,
            name: item.name,
            kind: 'MCP',
            syntax: `/mcp:${item.id}`,
            description: item.description || item.endpoint,
            scope: item.kind,
          })),
        skill: state.resources
          .filter((item) => item.section === 'skills')
          .map((item) => ({
            id: item.id,
            name: item.name,
            kind: 'Skill',
            syntax: `/skill:${item.id}`,
            description: item.description || t('已安装工作流技能'),
            scope: 'Skill',
          })),
      };
  const groups =
    picker?.kind === 'commands'
      ? connected
        ? commandGroups.filter((group) => ['skill', 'mcp', 'subagent'].includes(group.value))
        : commandGroups
      : availableReferenceGroups;
  const searchNeedle = picker?.query.trim().toLocaleLowerCase() ?? '';
  const options: PickerOption[] = picker
    ? (picker.category === 'all'
        ? groups.flatMap((group) => referenceOptions[group.value] ?? [])
        : (referenceOptions[picker.category] ?? [])
      ).filter(
        (item) =>
          (connected && item.kind === '文档') ||
          !searchNeedle ||
          item.name.toLocaleLowerCase().includes(searchNeedle) ||
          (item.syntax?.toLocaleLowerCase().includes(searchNeedle) ?? false) ||
          (item.description?.toLocaleLowerCase().includes(searchNeedle) ?? false)
      )
    : [];
  const active = Math.min(picker?.active ?? 0, Math.max(0, options.length - 1));
  const activeOptionId = options.length ? `${listId}-${active}` : undefined;

  useEffect(() => {
    if (activeOptionId) {
      document
        .getElementById(activeOptionId)
        ?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    }
  }, [activeOptionId]);

  const commitDraft = (value: string, refs: ChatReference[]) => {
    latestDraft.current = { input: value, references: refs };
    onDraftChange(value, refs);
  };
  const closePanel = (returnFocus = false) => {
    setPicker(null);
    setRequestedCursor(undefined);
    setWebOpen(false);
    if (returnFocus) {
      requestAnimationFrame(() => textarea.current?.focus({ preventScroll: true }));
    }
  };
  const openPicker = (kind: Picker['kind'], category = 'all') => {
    setWebOpen(false);
    setRequestedCursor(undefined);
    setPicker({ kind, category, query: '', active: 0 });
    requestAnimationFrame(() => searchField.current?.focus({ preventScroll: true }));
  };
  const updateFromCursor = (
    value: string,
    start: number,
    end: number,
    isSelectionChange = false
  ) => {
    const token = start === end ? composerToken(value, end) : null;
    setWebOpen(false);
    if (token?.query !== picker?.query) {
      setRequestedCursor(undefined);
    }
    setPicker((current) => {
      if (isSelectionChange && !current?.token) {
        return current;
      }
      if (!token) {
        return null;
      }
      const kind = token.symbol === '@' ? 'references' : 'commands';
      if (
        current?.token?.start === token.start &&
        current.token.end === token.end &&
        current.token.query === token.query &&
        current.token.symbol === token.symbol
      ) {
        return current;
      }
      const category =
        current?.token?.start === token.start && current.kind === kind ? current.category : 'all';
      return { kind, token, category, query: token.query, active: 0 };
    });
  };
  const isChosen = (item: ChatReference) =>
    references.some((reference) => reference.id === item.id && reference.kind === item.kind);
  const pick = (item: PickerOption) => {
    if (!picker) {
      return;
    }
    if (item.localPath) {
      const localPath = item.localPath;
      const token = picker.token;
      void (async () => {
        try {
          const file = await readLocalSpaceFile(localPath);
          const id = crypto.randomUUID();
          await saveFile(id, file);
          const current = latestDraft.current;
          commitDraft(removeComposerToken(current.input, token), [
            ...current.references,
            { id, name: item.name, kind: '本地文件上传' },
          ]);
          notifications.show({
            message: t('已从本地空间读取并上传引用「{value0}」', { value0: item.name }),
          });
          closePanel(true);
        } catch (error) {
          notifications.show({
            color: 'red',
            message: error instanceof Error ? error.message : t('读取本地文件失败'),
          });
        }
      })();
      return;
    }
    const ref: ChatReference = {
      id: item.id,
      name: item.syntax ? `${item.syntax} ${item.name}` : item.name,
      kind: item.kind,
    };
    const next = isChosen(ref)
      ? references.filter((reference) => reference.id !== ref.id || reference.kind !== ref.kind)
      : [...references, ref];
    if (connected && next.length > 4) {
      notifications.show({ color: 'orange', message: t('每条消息最多引用四份资料') });
      return;
    }
    const caret = picker.token?.start;
    commitDraft(removeComposerToken(input, picker.token), next);
    if (picker.kind === 'commands') {
      closePanel(true);
    } else {
      setPicker({ ...picker, token: undefined });
    }
    if (caret !== undefined) {
      requestAnimationFrame(() => {
        if (document.activeElement === textarea.current) {
          textarea.current?.setSelectionRange(caret, caret);
        }
      });
    }
  };
  const handlePickerKey = (event: KeyboardEvent<HTMLElement>) => {
    if (!picker || event.nativeEvent.isComposing || event.defaultPrevented) {
      return false;
    }
    if (event.key === 'Escape') {
      event.preventDefault();
      closePanel(true);
      return true;
    }
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault();
      const offset = event.key === 'ArrowDown' ? 1 : -1;
      setPicker({ ...picker, active: Math.max(0, Math.min(active + offset, options.length - 1)) });
      return true;
    }
    if (!event.shiftKey && (event.key === 'Enter' || (event.key === 'Tab' && options.length))) {
      event.preventDefault();
      if (options[active]) {
        pick(options[active]);
        if (event.key === 'Tab' && picker.kind === 'references') {
          closePanel(true);
        }
      }
      return true;
    }
    return false;
  };
  const openWebReference = () => {
    setPicker(null);
    setWebAddress('');
    setWebError('');
    setWebOpen(true);
    requestAnimationFrame(() => urlField.current?.focus({ preventScroll: true }));
  };
  const addWebReference = () => {
    const url = referenceUrl(webAddress);
    if (!url) {
      setWebError(t('请输入有效的 HTTP 或 HTTPS 链接'));
      return;
    }
    const item = {
      id: url.href,
      name: url.hostname + (url.pathname === '/' ? '' : url.pathname),
      kind: '网页',
    };
    if (!isChosen(item)) {
      commitDraft(input, [...references, item]);
    }
    closePanel(true);
  };
  const upload = async (files: File[]) => {
    if (!files.length || uploading.current || connected?.sending) {
      return;
    }
    uploading.current = true;
    setBusy(true);
    try {
      if (connected && latestDraft.current.references.length + files.length > 4) {
        throw new Error(t('每条消息最多引用四份资料'));
      }
      const added: ChatReference[] = connected ? connected.stageFiles(files) : [];
      if (!connected) {
        for (const file of files) {
          const id = crypto.randomUUID();
          await saveFile(id, file);
          added.push({ id, name: file.name, kind: '附件' });
        }
      }
      const current = latestDraft.current;
      commitDraft(current.input, [...current.references, ...added]);
    } catch (error) {
      notifications.show({
        color: 'red',
        message: error instanceof Error ? error.message : t('文件未保存'),
      });
    } finally {
      uploading.current = false;
      setBusy(false);
      fileReset.current?.();
    }
  };
  const paste = (event: ClipboardEvent<HTMLTextAreaElement>) => {
    if (event.clipboardData.files.length) {
      event.preventDefault();
      void upload(Array.from(event.clipboardData.files));
    }
  };
  const send = () => {
    if (connected && (!connected.canSend || (connected.sending && !connected.allowSendWhileBusy))) {
      return;
    }
    closePanel();
    onSend();
  };

  return (
    <Popover
      open={!!picker || webOpen}
      onOpenChange={(open) => {
        if (!open) {
          closePanel();
        }
      }}
    >
      <PopoverAnchor asChild>
        <div
          className={composerStyles.composer}
          data-picker-open={!!picker || webOpen}
          onDragOver={(event) => {
            if (event.dataTransfer.types.includes('Files')) {
              event.preventDefault();
            }
          }}
          onDrop={(event) => {
            if (event.dataTransfer.files.length) {
              event.preventDefault();
              void upload(Array.from(event.dataTransfer.files));
            }
          }}
        >
          {!!references.length && (
            <Group gap={6} mb="xs">
              {references.map((item) => (
                <Badge
                  key={`${item.kind}:${item.id}`}
                  color="gray"
                  variant="light"
                  fw={400}
                  rightSection={
                    <ActionIcon
                      size={16}
                      color="gray"
                      variant="transparent"
                      aria-label={t('移除引用{value0}', { value0: item.name })}
                      onClick={() =>
                        commitDraft(
                          input,
                          references.filter(
                            (reference) =>
                              !(reference.id === item.id && reference.kind === item.kind)
                          )
                        )
                      }
                    >
                      <X size={10} />
                    </ActionIcon>
                  }
                >
                  {t(item.kind)} · {item.name}
                </Badge>
              ))}
            </Group>
          )}
          <Textarea
            ref={textarea}
            aria-label={t('对话内容')}
            aria-controls={picker ? listId : undefined}
            aria-activedescendant={picker ? activeOptionId : undefined}
            variant="unstyled"
            placeholder={
              connected
                ? t('发送消息，/ 选择技能，@ 引用资料')
                : t('发送消息，/ 调用技能与服务，@ 引用资料')
            }
            readOnly={connected?.sending && !connected.allowSendWhileBusy}
            maxLength={connected ? 20000 : undefined}
            value={input}
            onPaste={paste}
            onChange={(event) => {
              const field = event.currentTarget;
              commitDraft(field.value, references);
              if (!(event.nativeEvent as InputEvent).isComposing) {
                updateFromCursor(field.value, field.selectionStart, field.selectionEnd);
              }
            }}
            onCompositionEnd={(event) => {
              const field = event.currentTarget;
              updateFromCursor(field.value, field.selectionStart, field.selectionEnd);
            }}
            onSelect={(event) => {
              if (picker?.token) {
                const field = event.currentTarget;
                updateFromCursor(field.value, field.selectionStart, field.selectionEnd, true);
              }
            }}
            onKeyDown={(event) => {
              if (
                !handlePickerKey(event) &&
                event.key === 'Enter' &&
                !event.shiftKey &&
                !event.nativeEvent.isComposing &&
                !busy
              ) {
                event.preventDefault();
                send();
              }
            }}
            autosize
            minRows={2}
            maxRows={10}
            styles={{
              input: { fontSize: 14, lineHeight: 1.65, padding: '2px 2px 8px', minHeight: 0 },
            }}
          />
          <Group justify="space-between" wrap="nowrap" className={composerStyles.composerFooter}>
            <Group gap={4} wrap="nowrap">
              <FileButton multiple resetRef={fileReset} onChange={upload}>
                {(uploadProps) => (
                  <Menu position="top-start" offset={6} width={196}>
                    <Menu.Target>
                      <button
                        type="button"
                        className={composerStyles.composerIconBtn}
                        aria-label={t('添加附件或引用')}
                        title={t('上传文件、引用资料或网页链接')}
                        disabled={busy || connected?.sending}
                      >
                        <Plus size={19} strokeWidth={1.7} />
                      </button>
                    </Menu.Target>
                    <Menu.Dropdown>
                      <Menu.Item {...uploadProps} leftSection={<Paperclip size={15} />}>
                        {t('上传本地文件')}
                      </Menu.Item>
                      <Menu.Sub position="right-start" offset={5}>
                        <Menu.Sub.Target>
                          <Menu.Sub.Item leftSection={<AtSign size={15} />}>
                            {t('引用资料')}
                          </Menu.Sub.Item>
                        </Menu.Sub.Target>
                        <Menu.Sub.Dropdown miw={158}>
                          {availableReferenceGroups.map(({ value, label, icon: Icon }) => (
                            <Menu.Item
                              key={value}
                              leftSection={<Icon size={15} />}
                              onClick={() => openPicker('references', value)}
                            >
                              {t(label)}
                            </Menu.Item>
                          ))}
                          {!connected && (
                            <Menu.Item leftSection={<Globe size={15} />} onClick={openWebReference}>
                              {t('网页链接')}
                            </Menu.Item>
                          )}
                        </Menu.Sub.Dropdown>
                      </Menu.Sub>
                      {!connected && (
                        <Menu.Item leftSection={<Globe size={15} />} onClick={openWebReference}>
                          {t('引用网页链接')}
                        </Menu.Item>
                      )}
                    </Menu.Dropdown>
                  </Menu>
                )}
              </FileButton>
              <ExecutionPermissionSelect disabled={connected?.sending} />
            </Group>
            <Group gap={6} wrap="nowrap">
              {connected ? (
                connected.models?.length ? (
                  <select
                    aria-label={t('对话模型')}
                    style={{ minWidth: 0, maxWidth: 'min(32vw, 240px)', textOverflow: 'ellipsis' }}
                    value={modelConnectionId ?? ''}
                    disabled={connected.sending}
                    onChange={(event) => onModelChange(event.currentTarget.value)}
                  >
                    <option value="" disabled>
                      {t('选择可用模型')}
                    </option>
                    {connected.models.map((model) => (
                      <option key={model.id} value={model.id}>
                        {model.name} · {model.model}
                      </option>
                    ))}
                  </select>
                ) : (
                  <Text size="xs" c="dimmed">
                    {connected.model ?? t('服务端模型未配置')}
                  </Text>
                )
              ) : (
                <ModelSelect models={models} value={modelConnectionId} onChange={onModelChange} />
              )}
              <button
                type="button"
                aria-label={t('发送消息')}
                className={composerStyles.composerSendBtn}
                data-ready={
                  !(
                    busy ||
                    connected?.canSend === false ||
                    (connected?.sending && !connected.allowSendWhileBusy) ||
                    (!input.trim() && !references.length)
                  )
                }
                disabled={
                  busy ||
                  connected?.canSend === false ||
                  (connected?.sending && !connected.allowSendWhileBusy) ||
                  (!input.trim() && !references.length)
                }
                onClick={send}
              >
                <ArrowUp size={17} strokeWidth={2} />
              </button>
            </Group>
          </Group>
        </div>
      </PopoverAnchor>
      <PopoverContent
        side="top"
        align="start"
        sideOffset={8}
        avoidCollisions={false}
        style={{ width: 'min(520px, calc(100vw - 32px))', padding: 0 }}
        onOpenAutoFocus={(event) => event.preventDefault()}
        onCloseAutoFocus={(event) => event.preventDefault()}
        onInteractOutside={(event) => {
          if ((event.target as HTMLElement).closest('[data-picker-open]')) {
            event.preventDefault();
          }
        }}
        className={composerStyles.composerDropdown}
        onKeyDown={(event) => {
          if (event.key === 'Escape' && !event.defaultPrevented) {
            event.preventDefault();
            closePanel(true);
          }
        }}
      >
        {picker && (
          <>
            <Group gap={6} wrap="nowrap" className={composerStyles.composerPickerSearch}>
              <TextInput
                ref={searchField}
                variant="unstyled"
                flex={1}
                size="sm"
                placeholder={
                  picker.kind === 'references'
                    ? t('筛选知识库、文件、数据库或历史对话…')
                    : t('输入命令（如 /long-task）或筛选 Skill / Subagent / MCP…')
                }
                aria-label={
                  picker.kind === 'references' ? t('搜索可引用的资料') : t('搜索指令、技能与服务')
                }
                aria-controls={listId}
                aria-activedescendant={activeOptionId}
                leftSection={
                  picker.kind === 'commands' ? <Terminal size={15} /> : <Search size={15} />
                }
                value={picker.query}
                onChange={(event) => {
                  setRequestedCursor(undefined);
                  setPicker({ ...picker, query: event.currentTarget.value, active: 0 });
                }}
                onKeyDown={handlePickerKey}
              />
              <button
                type="button"
                className={composerStyles.composerIconBtn}
                aria-label={t('关闭候选列表')}
                onClick={() => closePanel(true)}
              >
                <X size={14} />
              </button>
            </Group>
            <div
              className={composerStyles.composerPickerTabs}
              aria-label={t('候选分类')}
              role="group"
            >
              {[{ value: 'all', label: t('全部') }, ...groups].map(({ value, label }) => (
                <UnstyledButton
                  key={value}
                  className={composerStyles.composerPickerTab}
                  aria-pressed={picker.category === value}
                  onClick={() => setPicker({ ...picker, category: value, active: 0 })}
                >
                  {t(label)}
                </UnstyledButton>
              ))}
            </div>
            <div
              id={listId}
              role="listbox"
              aria-label={picker.kind === 'references' ? t('可引用的资料') : t('指令、技能与服务')}
              aria-multiselectable={picker.kind === 'references' || undefined}
              className={composerStyles.composerPickerList}
            >
              {options.map((item, index) => {
                const Icon = item.localPath
                  ? HardDrive
                  : item.id === 'cmd-long-task'
                    ? Layers
                    : (groups.find((group) => group.kind === item.kind)?.icon ?? FileText);
                const selected = isChosen({
                  id: item.id,
                  name: item.syntax ? `${item.syntax} ${item.name}` : item.name,
                  kind: item.kind,
                });
                return (
                  <UnstyledButton
                    key={`${item.kind}:${item.id}`}
                    id={`${listId}-${index}`}
                    role="option"
                    aria-selected={selected}
                    className={composerStyles.composerPickerOption}
                    data-active={index === active}
                    onMouseDown={(event) => event.preventDefault()}
                    onClick={() => pick(item)}
                  >
                    <span className={composerStyles.composerOptionIcon}>
                      <Icon size={15} strokeWidth={1.7} />
                    </span>
                    <div className={composerStyles.composerOptionBody}>
                      <div className={composerStyles.composerOptionHead}>
                        <span className={composerStyles.composerOptionTitle}>
                          {item.id.startsWith('cmd-') || item.id.startsWith('biz-')
                            ? t(item.name)
                            : item.name}
                        </span>
                        {item.syntax && (
                          <code className={composerStyles.composerOptionSyntax}>{item.syntax}</code>
                        )}
                      </div>
                      {item.description && (
                        <div className={composerStyles.composerOptionDesc}>
                          {item.id.startsWith('cmd-') || item.id.startsWith('biz-')
                            ? t(item.description)
                            : item.description}
                        </div>
                      )}
                    </div>
                    <span className={composerStyles.composerOptionMeta}>
                      {t(item.scope ?? item.kind)}
                    </span>
                    {selected && <Check size={14} className={classes.chatPinIcon} />}
                  </UnstyledButton>
                );
              })}
              {connected && showDocuments && documentLoading && (
                <Text size="sm" c="dimmed" py="md" px="sm" role="status">
                  {t('正在查询文档…')}
                </Text>
              )}
              {connected && showDocuments && documentError && (
                <Group px="sm" py="md" role="alert">
                  <Text size="sm">{documentError}</Text>
                  <Button
                    variant="subtle"
                    size="compact-xs"
                    onClick={() => setSearchAttempt((value) => value + 1)}
                  >
                    {t('重试')}
                  </Button>
                </Group>
              )}
              {!options.length &&
                !(connected && showDocuments && (documentLoading || documentError)) && (
                  <Text size="sm" c="dimmed" py="md" px="sm">
                    {picker.category === 'files' && !picker.query
                      ? t('可在知识库的个人空间上传文件。')
                      : t('没有匹配的候选项目')}
                  </Text>
                )}
            </div>
            <Group justify="space-between" className={composerStyles.composerPickerFooter}>
              <Text size="xs" c="dimmed">
                {t('↑↓ 选择 · Enter / Tab 确认 · Esc 关闭')}
              </Text>
              <Group gap={6}>
                {picker.kind === 'references' &&
                  connected &&
                  showDocuments &&
                  documentCursor &&
                  !documentLoading &&
                  !documentError && (
                    <Button
                      variant="subtle"
                      size="compact-xs"
                      onClick={() => setRequestedCursor(documentCursor)}
                    >
                      {t('更多文档')}
                    </Button>
                  )}
                <Button
                  variant="subtle"
                  color="gray"
                  size="compact-xs"
                  onClick={() => closePanel(true)}
                >
                  {t('完成')}
                </Button>
              </Group>
            </Group>
          </>
        )}
        {webOpen && (
          <form
            className={composerStyles.composerWebForm}
            onSubmit={(event) => {
              event.preventDefault();
              addWebReference();
            }}
          >
            <TextInput
              ref={urlField}
              label={t('引用网页链接')}
              placeholder="https://"
              value={webAddress}
              error={webError}
              onChange={(event) => {
                setWebAddress(event.currentTarget.value);
                setWebError('');
              }}
            />
            <Group justify="flex-end" gap={6} mt="sm">
              <Button
                size="compact-sm"
                variant="subtle"
                color="gray"
                onClick={() => closePanel(true)}
              >
                {t('取消')}
              </Button>
              <Button size="compact-sm" type="submit">
                {t('添加引用')}
              </Button>
            </Group>
          </form>
        )}
      </PopoverContent>
    </Popover>
  );
}
