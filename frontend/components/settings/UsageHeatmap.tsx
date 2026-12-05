'use client';

import dayjs from 'dayjs';
import { Tooltip, TooltipContent, TooltipTrigger } from '@/components/ui/tooltip';
import { usageData } from '@/lib/preview-data';
import { useUiLanguage, useUiText } from '@/lib/ui-text';

/** Example account activity rendered as a keyboard-readable heatmap with shadcn tooltips. */
export function UsageHeatmap({ daily }: { daily?: Record<string, number> }) {
  const t = useUiText();
  const language = useUiLanguage();
  const data = daily ?? usageData();
  const entries = Object.entries(data);
  const offset = entries.length ? dayjs(entries[0][0]).day() : 0;
  const months = [...new Set(entries.map(([date]) => dayjs(date).format('YYYY-MM')))];
  const colors = ['var(--nex-subtle)', '#bdcbed', '#879fda', '#556fb5', '#354e8b'];
  return (
    <div
      className="nex-usage-heatmap"
      aria-label={t(daily ? '过去一年真实对话活动' : '过去一年活动趋势（示例）')}
    >
      <div className="nex-usage-months">
        {months.map((month) => (
          <span key={month}>
            {new Intl.DateTimeFormat(language, { month: 'short' }).format(
              new Date(`${month}-01T12:00:00`)
            )}
          </span>
        ))}
      </div>
      <div className="nex-usage-cells" role="group" aria-label={t('每日活动')}>
        {Array.from({ length: offset }, (_, index) => (
          <span key={`space-${index}`} />
        ))}
        {entries.map(([date, value]) => (
          <Tooltip key={date}>
            <TooltipTrigger asChild>
              <button
                type="button"
                aria-label={
                  t('{date} · {count} 次活动', { date, count: value }) +
                  (daily ? '' : t('（示例）'))
                }
                style={{ background: colors[value === 0 ? 0 : Math.min(4, Math.ceil(value / 32))] }}
              />
            </TooltipTrigger>
            <TooltipContent>
              {t('{date} · {count} 次活动', { date, count: value })}
              {daily ? '' : t('（示例）')}
            </TooltipContent>
          </Tooltip>
        ))}
      </div>
      <div className="nex-usage-legend">
        <span>{t('较少')}</span>
        {colors.map((color) => (
          <span key={color} style={{ background: color }} />
        ))}
        <span>{t('较多')}</span>
      </div>
    </div>
  );
}
