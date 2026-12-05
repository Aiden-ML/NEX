'use client';

import dayjs from 'dayjs';
import { useRef, useState } from 'react';
import zhLocale from '@fullcalendar/core/locales/zh-cn';
import dayGridPlugin from '@fullcalendar/daygrid';
import interactionPlugin from '@fullcalendar/interaction';
import listPlugin from '@fullcalendar/list';
import multiMonthPlugin from '@fullcalendar/multimonth';
import FullCalendar from '@fullcalendar/react';
import timeGridPlugin from '@fullcalendar/timegrid';
import { ChevronLeft, ChevronRight } from 'lucide-react';
import { AppActionIcon, AppButton } from '@/components/ui/AppButton';
import { Tabs, TabsList, TabsTrigger } from '@/components/ui/tabs';
import type { PlatformState } from '@/lib/platform';
import { useReducedMotion } from '@/lib/ui-hooks';
import { useUiLanguage, useUiText } from '@/lib/ui-text';
import './calendar.css';
type CalendarEvent = PlatformState['events'][number];
type View = 'day' | 'week' | 'month' | 'year' | 'agenda';
const views = {
  day: 'timeGridDay',
  week: 'timeGridWeek',
  month: 'dayGridMonth',
  year: 'multiMonthYear',
  agenda: 'listWeek',
};
const captions = { day: '日', week: '周', month: '月', year: '年', agenda: '日程' };
type Props = {
  defaultDate?: string;
  defaultView?: Exclude<View, 'agenda'>;
  events: CalendarEvent[];
  locale?: string;
  labels?: Record<string, string | ((count: number) => string)>;
  layout?: string;
  withAgenda?: boolean;
  withEventsDragAndDrop?: boolean;
  onDayClick?: (date: string) => void;
  onEventClick?: (event: CalendarEvent) => void;
  onEventDrop?: (change: {
    eventId: string;
    newStart: string;
    newEnd: string;
  }) => void | boolean | Promise<void | boolean>;
};
/** Shadcn navigation around FullCalendar's view and drag engines; saved dates remain local. */
export function CalendarSchedule({
  defaultDate,
  defaultView = 'month',
  events,
  locale: requestedLocale,
  labels = {},
  withAgenda,
  withEventsDragAndDrop,
  onDayClick,
  onEventClick,
  onEventDrop,
}: Props) {
  const t = useUiText();
  const language = useUiLanguage();
  const locale = requestedLocale ?? (language === 'en' ? 'en' : 'zh-cn');
  const calendar = useRef<FullCalendar>(null);
  const [view, setView] = useState<View>(defaultView);
  const [title, setTitle] = useState('');
  const reducedMotion = useReducedMotion();
  const label = (key: string, fallback: string) =>
    t(typeof labels[key] === 'string' ? (labels[key] as string) : fallback);
  const move = async (event: import('@fullcalendar/core').EventApi, revert: () => void) => {
    try {
      const result = await onEventDrop?.({
        eventId: event.id,
        newStart: dayjs(event.start).format('YYYY-MM-DD HH:mm:ss'),
        newEnd: dayjs(event.end ?? event.start).format('YYYY-MM-DD HH:mm:ss'),
      });
      if (result === false) {
        revert();
      }
    } catch {
      revert();
    }
  };
  return (
    <section className="nex-calendar" aria-label={t('日程日历')}>
      <header className="nex-calendar-toolbar">
        <div className="nex-calendar-date-nav">
          <AppActionIcon
            variant="subtle"
            aria-label={label('previous', t('上一页'))}
            onClick={() => calendar.current?.getApi().prev()}
          >
            <ChevronLeft size={17} />
          </AppActionIcon>
          <AppActionIcon
            variant="subtle"
            aria-label={label('next', t('下一页'))}
            onClick={() => calendar.current?.getApi().next()}
          >
            <ChevronRight size={17} />
          </AppActionIcon>
          <h2 aria-live="polite">{title}</h2>
          <AppButton
            size="compact-xs"
            variant="default"
            onClick={() => calendar.current?.getApi().today()}
          >
            {label('today', t('今天'))}
          </AppButton>
        </div>
        <Tabs
          value={view}
          onValueChange={(value) => {
            setView(value as View);
            calendar.current?.getApi().changeView(views[value as View]);
          }}
        >
          <TabsList aria-label={t('日历视图')} className="nex-calendar-views">
            {(['day', 'week', 'month', 'year', ...(withAgenda ? ['agenda'] : [])] as View[]).map(
              (item) => (
                <TabsTrigger
                  key={item}
                  value={item}
                  aria-label={label(
                    `switchTo${item[0].toUpperCase()}${item.slice(1)}View`,
                    t('{value0}视图', { value0: t(captions[item]) })
                  )}
                >
                  {label(item, captions[item])}
                </TabsTrigger>
              )
            )}
          </TabsList>
        </Tabs>
      </header>
      <FullCalendar
        ref={calendar}
        plugins={[dayGridPlugin, timeGridPlugin, interactionPlugin, listPlugin, multiMonthPlugin]}
        initialDate={defaultDate}
        initialView={views[defaultView]}
        locale={locale.startsWith('zh') ? zhLocale : locale}
        firstDay={1}
        headerToolbar={false}
        height="auto"
        slotMinTime="06:00:00"
        nowIndicator
        dayMaxEvents={3}
        multiMonthMaxColumns={3}
        editable={!!withEventsDragAndDrop}
        eventStartEditable={!!withEventsDragAndDrop}
        eventDurationEditable={!!withEventsDragAndDrop}
        dragRevertDuration={reducedMotion ? 0 : 180}
        events={events.map((event) => ({
          ...event,
          start: event.start.replace(' ', 'T'),
          end: event.end.replace(' ', 'T'),
          color: undefined,
          backgroundColor: event.color.startsWith('#') ? event.color : 'var(--nex-accent-soft)',
          borderColor: 'transparent',
          textColor: 'var(--nex-text)',
          extendedProps: { original: event },
        }))}
        datesSet={(info) => setTitle(info.view.title)}
        dateClick={(info) => onDayClick?.(dayjs(info.date).format('YYYY-MM-DD'))}
        dayCellContent={(info) => (
          <button
            type="button"
            className="nex-calendar-day"
            aria-label={new Intl.DateTimeFormat(locale, { dateStyle: 'long' }).format(info.date)}
            onClick={(event) => {
              event.stopPropagation();
              onDayClick?.(dayjs(info.date).format('YYYY-MM-DD'));
            }}
          >
            {info.dayNumberText}
          </button>
        )}
        eventClick={(info) => onEventClick?.(info.event.extendedProps.original)}
        eventDrop={(info) => move(info.event, info.revert)}
        eventResize={(info) => move(info.event, info.revert)}
      />
    </section>
  );
}
