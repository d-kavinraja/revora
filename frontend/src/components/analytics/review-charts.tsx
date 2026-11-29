'use client';

import {
  Bar,
  BarChart,
  CartesianGrid,
  ComposedChart,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { formatCompact, formatDay, formatDayLong, formatInteger } from '@/lib/analytics-format';
import type { ReviewDailyPoint } from '@/lib/analytics-api';
import { useChartPalette } from './chart-theme';
import {
  ChartDataTable,
  ChartEmpty,
  ChartFrame,
  ChartLegend,
  ChartTooltipCard,
} from './chart-frame';
import { DataTable } from './data-table';

export function ReviewVolumeChart({ daily }: { daily: ReviewDailyPoint[] }) {
  const palette = useChartPalette();
  const rows = daily.map((point) => ({
    ...point,
    other: Math.max(0, point.reviews - point.reviews_completed - point.reviews_failed),
  }));
  const hasReviews = rows.some((point) => point.reviews > 0);

  return (
    <ChartFrame
      title="Review activity"
      subtitle={
        'Reviews per UTC day, dated by completion else creation · ' +
        formatInteger(daily.length) +
        ' days'
      }
      footnote="A day with no reviews is a real zero: the API fills every calendar day in the selected window."
    >
      {!hasReviews ? (
        <ChartEmpty message="No reviews were recorded in this window." />
      ) : (
        <>
          <ChartLegend
            items={[
              { label: 'Completed', color: palette.success },
              { label: 'Failed', color: palette.error },
              { label: 'Other status', color: palette.warning },
            ]}
          />
          <div className="mt-2 h-[260px] w-full sm:h-[300px]">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={rows} margin={{ top: 8, right: 8, left: -12, bottom: 0 }} barCategoryGap="18%">
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke={palette.grid} />
                <XAxis
                  dataKey="date"
                  tickFormatter={(value: string) => formatDay(value)}
                  axisLine={false}
                  tickLine={false}
                  tick={{ fontSize: 11, fill: palette.axis }}
                  minTickGap={24}
                />
                <YAxis
                  allowDecimals={false}
                  tickFormatter={(value: number) => formatCompact(value)}
                  axisLine={false}
                  tickLine={false}
                  tick={{ fontSize: 11, fill: palette.axis }}
                  width={44}
                />
                <Tooltip
                  cursor={{ fill: palette.surface }}
                  content={({ active, payload, label }) => {
                    if (!active || !payload?.length) return null;
                    const row = payload[0]?.payload as (typeof rows)[number] | undefined;
                    if (!row) return null;
                    return (
                      <ChartTooltipCard
                        label={formatDayLong(String(label))}
                        rows={[
                          { label: 'Reviews', value: formatInteger(row.reviews) },
                          { label: 'Completed', value: formatInteger(row.reviews_completed), color: palette.success },
                          { label: 'Failed', value: formatInteger(row.reviews_failed), color: palette.error },
                          { label: 'Other status', value: formatInteger(row.other), color: palette.warning },
                        ]}
                      />
                    );
                  }}
                />
                <Bar dataKey="reviews_completed" name="Completed" stackId="reviews" fill={palette.success} />
                <Bar dataKey="reviews_failed" name="Failed" stackId="reviews" fill={palette.error} />
                <Bar dataKey="other" name="Other status" stackId="reviews" fill={palette.warning} radius={[3, 3, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
          <ChartDataTable summary="View daily review counts as a table">
            <DataTable
              rows={rows}
              rowKey={(row) => row.date}
              minWidth={520}
              stickyHeader={false}
              caption="Reviews per UTC day by outcome"
              columns={[
                { key: 'date', label: 'Day', render: (row) => formatDayLong(row.date) },
                { key: 'reviews', label: 'Reviews', numeric: true, render: (row) => formatInteger(row.reviews) },
                {
                  key: 'completed',
                  label: 'Completed',
                  numeric: true,
                  render: (row) => formatInteger(row.reviews_completed),
                },
                { key: 'failed', label: 'Failed', numeric: true, render: (row) => formatInteger(row.reviews_failed) },
                { key: 'other', label: 'Other', numeric: true, render: (row) => formatInteger(row.other) },
              ]}
            />
          </ChartDataTable>
        </>
      )}
    </ChartFrame>
  );
}

export function FindingsTrendChart({ daily }: { daily: ReviewDailyPoint[] }) {
  const palette = useChartPalette();
  const hasFindings = daily.some(
    (point) => point.findings > 0 || point.suggestions > 0 || point.critical > 0,
  );

  return (
    <ChartFrame
      title="Findings over time"
      subtitle="Daily UTC findings and suggestions, with critical findings as a line"
      footnote="Suggestions are improvements, not issues, and are excluded from finding totals and severity. Critical is a subset of findings, shown as a line for comparison - it is not added to the bars."
    >
      {!hasFindings ? (
        <ChartEmpty message="No findings or suggestions were recorded in this window." />
      ) : (
        <>
          <ChartLegend
            items={[
              { label: 'Findings', color: palette.chart1 },
              { label: 'Suggestions', color: palette.chart3 },
              { label: 'Critical (of findings)', color: palette.error, dashed: true },
            ]}
          />
          <div className="mt-2 h-[260px] w-full sm:h-[300px]">
            <ResponsiveContainer width="100%" height="100%">
              <ComposedChart data={daily} margin={{ top: 8, right: 8, left: -12, bottom: 0 }} barCategoryGap="18%">
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke={palette.grid} />
                <XAxis
                  dataKey="date"
                  tickFormatter={(value: string) => formatDay(value)}
                  axisLine={false}
                  tickLine={false}
                  tick={{ fontSize: 11, fill: palette.axis }}
                  minTickGap={24}
                />
                <YAxis
                  allowDecimals={false}
                  tickFormatter={(value: number) => formatCompact(value)}
                  axisLine={false}
                  tickLine={false}
                  tick={{ fontSize: 11, fill: palette.axis }}
                  width={44}
                />
                <Tooltip
                  cursor={{ fill: palette.surface }}
                  content={({ active, payload, label }) => {
                    if (!active || !payload?.length) return null;
                    const row = payload[0]?.payload as ReviewDailyPoint | undefined;
                    if (!row) return null;
                    return (
                      <ChartTooltipCard
                        label={formatDayLong(String(label))}
                        rows={[
                          { label: 'Findings', value: formatInteger(row.findings), color: palette.chart1 },
                          { label: 'Critical', value: formatInteger(row.critical), color: palette.error },
                          { label: 'Suggestions', value: formatInteger(row.suggestions), color: palette.chart3 },
                        ]}
                      />
                    );
                  }}
                />
                <Bar dataKey="findings" name="Findings" fill={palette.chart1} radius={[3, 3, 0, 0]} />
                <Bar
                  dataKey="suggestions"
                  name="Suggestions"
                  fill={palette.chart3}
                  radius={[3, 3, 0, 0]}
                />
                <Line
                  type="monotone"
                  dataKey="critical"
                  name="Critical"
                  stroke={palette.error}
                  strokeWidth={2}
                  strokeDasharray="5 4"
                  dot={false}
                  activeDot={{ r: 3 }}
                />
              </ComposedChart>
            </ResponsiveContainer>
          </div>
          <ChartDataTable summary="View daily findings as a table">
            <DataTable
              rows={daily}
              rowKey={(row) => row.date}
              minWidth={540}
              stickyHeader={false}
              caption="Findings, suggestions and critical findings per UTC day"
              columns={[
                { key: 'date', label: 'Day', render: (row) => formatDayLong(row.date) },
                { key: 'findings', label: 'Findings', numeric: true, render: (row) => formatInteger(row.findings) },
                { key: 'critical', label: 'Critical', numeric: true, render: (row) => formatInteger(row.critical) },
                {
                  key: 'suggestions',
                  label: 'Suggestions',
                  numeric: true,
                  render: (row) => formatInteger(row.suggestions),
                },
              ]}
            />
          </ChartDataTable>
        </>
      )}
    </ChartFrame>
  );
}
