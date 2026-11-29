'use client';

import { useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { SegmentedControl } from '@/components/admin/metrics';
import {
  formatCompact,
  formatDay,
  formatDayLong,
  formatInteger,
  formatPercent,
  formatUsd,
} from '@/lib/analytics-format';
import type { UsageDailyPoint } from '@/lib/analytics-api';
import { useChartPalette } from './chart-theme';
import {
  ChartDataTable,
  ChartEmpty,
  ChartFrame,
  ChartLegend,
  ChartTooltipCard,
} from './chart-frame';
import { DataTable } from './data-table';

function percentOf(part: number, whole: number): string {
  return whole > 0 ? formatPercent(part / whole) : '—';
}

export function RequestsTrendChart({ daily }: { daily: UsageDailyPoint[] }) {
  const palette = useChartPalette();
  const rows = daily.map((point) => ({
    ...point,
    other: Math.max(0, point.requests - point.success - point.errors),
  }));
  const hasRequests = rows.some((point) => point.requests > 0);

  return (
    <ChartFrame
      title="Request activity"
      subtitle={'Daily UTC requests by outcome · ' + formatInteger(daily.length) + ' calendar days'}
      footnote="A day with no requests is a real zero: the API fills every calendar day in the selected window."
    >
      {!hasRequests ? (
        <ChartEmpty message="No AI requests were recorded in this window." />
      ) : (
        <>
          <ChartLegend
            items={[
              { label: 'Success', color: palette.success },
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
                          { label: 'Requests', value: formatInteger(row.requests) },
                          { label: 'Success', value: formatInteger(row.success), color: palette.success },
                          { label: 'Failed', value: formatInteger(row.errors), color: palette.error },
                          { label: 'Other status', value: formatInteger(row.other), color: palette.warning },
                          { label: 'Failure share', value: percentOf(row.errors, row.requests) },
                        ]}
                      />
                    );
                  }}
                />
                <Bar dataKey="success" name="Success" stackId="outcome" fill={palette.success} />
                <Bar dataKey="errors" name="Failed" stackId="outcome" fill={palette.error} />
                <Bar dataKey="other" name="Other status" stackId="outcome" fill={palette.warning} radius={[3, 3, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </div>
          <ChartDataTable summary="View daily request counts as a table">
            <DataTable
              rows={rows}
              rowKey={(row) => row.date}
              minWidth={520}
              stickyHeader={false}
              caption="AI requests per UTC day by outcome"
              columns={[
                { key: 'date', label: 'Day', render: (row) => formatDayLong(row.date) },
                { key: 'requests', label: 'Requests', numeric: true, render: (row) => formatInteger(row.requests) },
                { key: 'success', label: 'Success', numeric: true, render: (row) => formatInteger(row.success) },
                { key: 'errors', label: 'Failed', numeric: true, render: (row) => formatInteger(row.errors) },
                { key: 'other', label: 'Other', numeric: true, render: (row) => formatInteger(row.other) },
              ]}
            />
          </ChartDataTable>
        </>
      )}
    </ChartFrame>
  );
}

export function TokensAndCostChart({ daily }: { daily: UsageDailyPoint[] }) {
  const palette = useChartPalette();
  const [measure, setMeasure] = useState<'tokens' | 'cost'>('tokens');
  const tokens = daily.reduce(
    (sum, point) => sum + point.input_tokens + point.output_tokens,
    0,
  );
  const cost = daily.reduce((sum, point) => sum + point.cost_usd, 0);
  const hasData = measure === 'tokens' ? tokens > 0 : cost > 0;

  return (
    <ChartFrame
      title="Token throughput and recorded cost"
      subtitle={'Input and output tokens, or recorded cost, per UTC day · ' + formatInteger(daily.length) + ' days'}
      actions={
        <SegmentedControl
          ariaLabel="Trend measure"
          value={measure}
          onChange={(key) => setMeasure(key === 'cost' ? 'cost' : 'tokens')}
          options={[
            { key: 'tokens', label: 'Tokens' },
            { key: 'cost', label: 'Cost' },
          ]}
        />
      }
      footnote={
        measure === 'tokens'
          ? 'Input and output tokens exactly as recorded per request (provider-reported or estimated). A day with no usage is a real zero.'
          : 'Recorded cost in USD, exactly as stored (cost basis: recorded). It is account-level and is not attributed to individual repositories.'
      }
    >
      {!hasData ? (
        <ChartEmpty
          message={
            measure === 'tokens'
              ? 'No token usage was recorded in this window.'
              : 'No recorded cost in this window.'
          }
        />
      ) : (
        <>
          <ChartLegend
            items={
              measure === 'tokens'
                ? [
                    { label: 'Input tokens', color: palette.chart1 },
                    { label: 'Output tokens', color: palette.chart2 },
                  ]
                : [{ label: 'Recorded cost (USD)', color: palette.brand }]
            }
          />
          <div className="mt-2 h-[260px] w-full sm:h-[300px]">
            <ResponsiveContainer width="100%" height="100%">
              <BarChart
                data={daily}
                margin={{ top: 8, right: 8, left: -12, bottom: 0 }}
                barCategoryGap="18%"
              >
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
                  tickFormatter={(value: number) =>
                    measure === 'tokens' ? formatCompact(value) : '$' + formatCompact(value)
                  }
                  axisLine={false}
                  tickLine={false}
                  tick={{ fontSize: 11, fill: palette.axis }}
                  width={52}
                />
                <Tooltip
                  cursor={{ fill: palette.surface }}
                  content={({ active, payload, label }) => {
                    if (!active || !payload?.length) return null;
                    const row = payload[0]?.payload as UsageDailyPoint | undefined;
                    if (!row) return null;
                    return (
                      <ChartTooltipCard
                        label={formatDayLong(String(label))}
                        rows={
                          measure === 'tokens'
                            ? [
                                { label: 'Input', value: formatInteger(row.input_tokens), color: palette.chart1 },
                                { label: 'Output', value: formatInteger(row.output_tokens), color: palette.chart2 },
                                {
                                  label: 'Total',
                                  value: formatInteger(row.input_tokens + row.output_tokens),
                                },
                              ]
                            : [{ label: 'Recorded cost', value: formatUsd(row.cost_usd), color: palette.brand }]
                        }
                      />
                    );
                  }}
                />
                {measure === 'tokens' ? (
                  <>
                    <Bar dataKey="input_tokens" name="Input tokens" stackId="tokens" fill={palette.chart1} />
                    <Bar
                      dataKey="output_tokens"
                      name="Output tokens"
                      stackId="tokens"
                      fill={palette.chart2}
                      radius={[3, 3, 0, 0]}
                    />
                  </>
                ) : (
                  <Bar dataKey="cost_usd" name="Recorded cost" fill={palette.brand} radius={[3, 3, 0, 0]} />
                )}
              </BarChart>
            </ResponsiveContainer>
          </div>
          <ChartDataTable summary="View daily tokens and cost as a table">
            <DataTable
              rows={daily}
              rowKey={(row) => row.date}
              minWidth={560}
              stickyHeader={false}
              caption="Tokens and recorded cost per UTC day"
              columns={[
                { key: 'date', label: 'Day', render: (row) => formatDayLong(row.date) },
                { key: 'in', label: 'Input', numeric: true, render: (row) => formatInteger(row.input_tokens) },
                { key: 'out', label: 'Output', numeric: true, render: (row) => formatInteger(row.output_tokens) },
                {
                  key: 'total',
                  label: 'Total',
                  numeric: true,
                  render: (row) => formatInteger(row.input_tokens + row.output_tokens),
                },
                { key: 'cost', label: 'Recorded cost', numeric: true, render: (row) => formatUsd(row.cost_usd) },
              ]}
            />
          </ChartDataTable>
        </>
      )}
    </ChartFrame>
  );
}
