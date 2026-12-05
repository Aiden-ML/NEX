'use client';

import { useDeferredValue, useMemo, useRef, useState, useCallback } from 'react';
import dynamic from 'next/dynamic';
import { json } from '@codemirror/lang-json';
import { markdown } from '@codemirror/lang-markdown';
import { python } from '@codemirror/lang-python';
import { EditorView } from '@uiw/react-codemirror';
import { Code2, Columns2, Copy, Eye, Maximize2, Minimize2 } from 'lucide-react';
import { AppActionIcon as ActionIcon } from '@/components/ui/AppButton';
import { AppTooltip as Tooltip } from '@/components/ui/AppTooltip';
import { SelectionIndicator } from '@/components/ui/SelectionIndicator';
import { Skeleton } from '@/components/ui/skeleton';
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs';
import { useComputedColorScheme } from '@/components/ui/ThemeProvider';
import { notifications } from '@/lib/notifications';
import { useUiLanguage, useUiText } from '@/lib/ui-text';
import { useSelectionIndicator } from './useSelectionIndicator';
import classes from './editor.module.css';
import navigationStyles from './navigation.module.css';

const Editor = dynamic(() => import('@uiw/react-codemirror'), {
  ssr: false,
  loading: () => <EditorLoading />,
});

const MarkdownPreview = dynamic(() => import('./MarkdownPreview'), {
  loading: () => <EditorLoading preview />,
});

/** Keep asynchronous editor and preview loading labels in the active UI locale. */
function EditorLoading({ preview = false }: { preview?: boolean }) {
  const t = useUiText();
  return (
    <Skeleton
      style={{ height: 'var(--editor-height)' }}
      aria-label={preview ? t('正在打开预览') : t('正在打开编辑器')}
    />
  );
}

const modes = [
  { value: 'edit', label: '编辑', icon: Code2 },
  { value: 'split', label: '对照', icon: Columns2 },
  { value: 'preview', label: '预览', icon: Eye },
] as const;

/** CodeMirror integration for instructions and tool definitions. Editing never executes source code. */
export function CodeEditor({
  value,
  onChange,
  language = 'markdown',
  readOnly = false,
}: {
  value: string;
  onChange?: (value: string) => void;
  language?: 'markdown' | 'python' | 'json';
  readOnly?: boolean;
}) {
  const t = useUiText();
  const uiLanguage = useUiLanguage();
  const scheme = useComputedColorScheme('light');
  const [mode, setMode] = useState<'edit' | 'split' | 'preview'>(readOnly ? 'preview' : 'edit');
  const [expanded, setExpanded] = useState(false);
  const activeMode = language === 'markdown' ? mode : 'edit';
  const indicator = useSelectionIndicator(activeMode);
  const previewValue = useDeferredValue(value);
  const onChangeRef = useRef(onChange);
  onChangeRef.current = onChange;
  // Keep CodeMirror's configuration stable while its controlled draft changes on each keystroke.
  const handleChange = useCallback((content: string) => onChangeRef.current?.(content), []);
  const basicSetup = useMemo(
    () => ({
      foldGutter: true,
      highlightActiveLine: !readOnly,
      lineNumbers: true,
      highlightActiveLineGutter: !readOnly,
    }),
    [readOnly]
  );
  const extensions = useMemo(
    () => [
      language === 'python' ? python() : language === 'json' ? json() : markdown(),
      EditorView.lineWrapping,
      EditorView.contentAttributes.of({
        'aria-label': readOnly
          ? uiLanguage === 'en'
            ? 'Read-only content'
            : '只读内容'
          : uiLanguage === 'en'
            ? 'Content editor'
            : '内容编辑器',
      }),
    ],
    [language, readOnly, uiLanguage]
  );
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(value);
      notifications.show({ message: t('内容已复制') });
    } catch {
      notifications.show({ message: t('未能复制，请选中内容后手动复制'), color: 'orange' });
    }
  };
  return (
    <div className={classes.workspace} data-expanded={expanded}>
      <div className={classes.toolbar}>
        {language === 'markdown' ? (
          <Tabs
            value={activeMode}
            onValueChange={(nextMode) => setMode(nextMode as typeof mode)}
            className={classes.modeSwitch}
          >
            <TabsList
              aria-label={t('内容显示方式')}
              ref={indicator.parentRef}
              className="nex-editor-tabs"
            >
              <SelectionIndicator {...indicator} className={navigationStyles.tabIndicator} />
              {modes.map(({ value: nextMode, label, icon: Icon }) => (
                <TabsTrigger key={nextMode} ref={indicator.controlRef(nextMode)} value={nextMode}>
                  <Icon size={14} strokeWidth={1.7} />
                  {t(label)}
                </TabsTrigger>
              ))}
            </TabsList>
          </Tabs>
        ) : (
          <span className={classes.language}>
            <Code2 size={15} />
            {language === 'json' ? 'JSON' : 'Python'}
          </span>
        )}
        <div className={classes.actions}>
          {readOnly && <span className={classes.readOnly}>{t('只读')}</span>}
          <Tooltip label={t('复制内容')}>
            <ActionIcon
              type="button"
              variant="subtle"
              color="gray"
              aria-label={t('复制内容')}
              onClick={copy}
            >
              <Copy size={15} />
            </ActionIcon>
          </Tooltip>
          <Tooltip label={t(expanded ? '收起编辑区' : '展开编辑区')}>
            <ActionIcon
              type="button"
              variant="subtle"
              color="gray"
              aria-label={t(expanded ? '收起编辑区' : '展开编辑区')}
              aria-pressed={expanded}
              onClick={() => setExpanded(!expanded)}
            >
              {expanded ? <Minimize2 size={15} /> : <Maximize2 size={15} />}
            </ActionIcon>
          </Tooltip>
        </div>
      </div>
      <div className={classes.editorGrid} data-mode={activeMode}>
        <div className={classes.source} hidden={activeMode === 'preview'}>
          <Editor
            value={value}
            onChange={handleChange}
            height="var(--editor-height)"
            theme={scheme}
            readOnly={readOnly}
            editable={!readOnly}
            indentWithTab={false}
            extensions={extensions}
            placeholder={t('从这里开始写作，支持 Markdown 排版…')}
            basicSetup={basicSetup}
          />
        </div>
        {activeMode !== 'edit' && (
          <div className={classes.preview} aria-label={t('Markdown 预览')}>
            <MarkdownPreview value={previewValue} />
          </div>
        )}
      </div>
      <div className={classes.statusbar}>
        <span>
          {language === 'markdown' ? 'Markdown' : language === 'json' ? 'JSON' : 'Python'}
          <span>
            {t('{characters} 字符 · {lines} 行', {
              characters: value.length.toLocaleString(uiLanguage),
              lines: value.split('\n').length.toLocaleString(uiLanguage),
            })}
          </span>
        </span>
        <span>{t(activeMode === 'preview' ? '排版预览' : '自动换行 · Tab 切换焦点')}</span>
      </div>
    </div>
  );
}
