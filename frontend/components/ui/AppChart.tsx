'use client';

import { Area, AreaChart, Bar, BarChart, CartesianGrid, XAxis, YAxis } from 'recharts';
import { ChartContainer, ChartTooltip, ChartTooltipContent } from './chart';

function formatAxisTick(value: number) {
  if (Math.abs(value) >= 10000) {
    return `${(value / 1000).toFixed(0)}k`;
  }
  return String(value);
}

/** Shadcn chart tokens and tooltips around Recharts; metric labels remain visible to screen readers. */
export function AppChart({
  data,
  dataKey,
  metric,
  label,
  variant = 'area',
}: {
  data: Record<string, string | number>[];
  dataKey: string;
  metric: string;
  label: string;
  variant?: 'area' | 'bar';
}) {
  const chartMargin = { top: 10, right: 18, left: 6, bottom: 8 };
  const chart =
    variant === 'area' ? (
      <AreaChart data={data} margin={chartMargin} accessibilityLayer>
        <CartesianGrid vertical={false} />
        <XAxis dataKey={dataKey} tickLine={false} axisLine={false} minTickGap={18} />
        <YAxis width={52} tickFormatter={formatAxisTick} tickLine={false} axisLine={false} />
        <ChartTooltip content={<ChartTooltipContent />} />
        <Area
          type="natural"
          dataKey={metric}
          stroke={`var(--color-${metric})`}
          fill={`var(--color-${metric})`}
          fillOpacity={0.14}
          strokeWidth={2}
          isAnimationActive={false}
        />
      </AreaChart>
    ) : (
      <BarChart data={data} margin={chartMargin} accessibilityLayer>
        <CartesianGrid vertical={false} />
        <XAxis
          dataKey={dataKey}
          tickLine={false}
          axisLine={false}
          interval={0}
          tick={{ fontSize: 11 }}
        />
        <YAxis width={52} tickFormatter={formatAxisTick} tickLine={false} axisLine={false} />
        <ChartTooltip content={<ChartTooltipContent />} />
        <Bar
          dataKey={metric}
          fill={`var(--color-${metric})`}
          radius={[4, 4, 0, 0]}
          maxBarSize={48}
          isAnimationActive={false}
        />
      </BarChart>
    );
  return (
    <ChartContainer
      config={{ [metric]: { label, color: 'var(--nex-accent)' } }}
      className="nex-chart"
      aria-label={label}
    >
      {chart}
    </ChartContainer>
  );
}
