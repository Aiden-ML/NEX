'use client';

import { memo } from 'react';
import { FileText } from 'lucide-react';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import { useUiText } from '@/lib/ui-text';
import classes from './editor.module.css';

/** Render Markdown as React nodes; raw HTML is deliberately left as text, never executed. */
export default memo(function MarkdownPreview({
  value,
  onInternalLink,
}: {
  value: string;
  onInternalLink?: (href: string) => void;
}) {
  const t = useUiText();
  if (!value.trim()) {
    return (
      <div className={classes.previewEmpty}>
        <FileText size={30} strokeWidth={1.3} />
        <strong>{t('内容将在这里呈现')}</strong>
        <span>{t('写下标题、列表或表格，随时查看排版。')}</span>
      </div>
    );
  }
  return (
    <article className={classes.markdown}>
      <Markdown
        remarkPlugins={[remarkGfm]}
        components={{
          a: ({ children, href }) => (
            <a
              href={href}
              target={href?.startsWith('#') ? undefined : '_blank'}
              rel="noopener noreferrer"
              onClick={
                href?.startsWith('#') && onInternalLink
                  ? (event) => {
                      event.preventDefault();
                      onInternalLink(href);
                    }
                  : undefined
              }
            >
              {children}
            </a>
          ),
          img: ({ alt }) => (
            <span className={classes.imageReference}>
              {alt
                ? t('图片引用：{alt}（不自动加载远程图片）', { alt })
                : t('图片引用（不自动加载远程图片）')}
            </span>
          ),
        }}
      >
        {value}
      </Markdown>
    </article>
  );
});
