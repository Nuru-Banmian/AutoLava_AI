import { eachDayOfInterval, format, parseISO, subMonths } from "date-fns";
import { useEffect, useRef, useState } from "react";

import type { ChartsResponse } from "@/api/types";
import { formatWholeEuro } from "@/lib/user-api";

interface Point {
  date: string;
  label: string;
  amount: number | null;
  missing: string;
}

export function trendPoints(data: ChartsResponse, today: string, monthly: boolean): Point[] {
  const end = parseISO(today);
  if (monthly) {
    const totals = new Map(data.monthly.map(row => [row.month, row.monthly_total_income]));
    return Array.from({ length: 6 }, (_, index) => {
      const date = format(subMonths(end, 5 - index), "yyyy-MM");
      return { date, label: Number(date.slice(5)) + "月", amount: totals.get(date) ?? null, missing: "暂无数据" };
    });
  }
  const records = new Map(data.daily.map(row => [row.date, row]));
  return eachDayOfInterval({ start: parseISO(today.slice(0, 7) + "-01"), end }).map(day => {
    const date = format(day, "yyyy-MM-dd");
    const row = records.get(date);
    return {
      date, label: format(day, "d") + "日",
      amount: row?.is_open === "未统计" ? null : row?.revenue ?? null,
      missing: row ? "未统计" : "未录入",
    };
  });
}

function axisStep(max: number) {
  const rough = Math.max(1, max / 4);
  const base = Math.max(1, 10 ** Math.floor(Math.log10(rough)) / 4);
  return Math.ceil(rough / base) * base;
}

export function HomeTrend({ data, monthly, today }: { data: ChartsResponse; monthly: boolean; today: string }) {
  const points = trendPoints(data, today, monthly);
  const chart = useRef<HTMLDivElement>(null);
  const [{ width, height }, setSize] = useState({ width: 520, height: 208 });
  const [selected, setSelected] = useState<number | null>(null);
  useEffect(() => {
    const node = chart.current;
    if (!node || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => {
      const { width, height } = entry.contentRect;
      if (width && height) setSize({ width, height });
    });
    observer.observe(node);
    return () => observer.disconnect();
  }, []);

  const amounts = points.flatMap(point => point.amount == null ? [] : [point.amount]);
  const step = axisStep(Math.max(0, ...amounts));
  const tick = (value: number) => new Intl.NumberFormat("de-DE", {
    notation: value >= 1_000_000 ? "compact" : "standard", maximumFractionDigits: 1,
  }).format(value);
  const left = Math.max(34, tick(step * 4).length * 7 + 14);
  const span = Math.max(1, width - left - 16);
  const last = points.length - 1;
  const x = (index: number) => left + span * (last ? index / last : 0.5);
  const bottom = height - 31;
  const y = (amount: number) => bottom - (bottom - 15) * amount / (4 * step);
  const path = points.map(({ amount }, i) => amount === null ? "" :
    `${points[i - 1]?.amount == null ? "M" : "L"}${x(i)},${y(amount)}`).join(" ");
  const ticks = Math.min(points.length, Math.max(2, Math.floor(span / 41) + 1), monthly ? 6 : 8);
  const indices = Array.from({ length: ticks }, (_, i) => Math.round(i * last / Math.max(1, ticks - 1)));
  const index = Math.min(selected ?? last, last);
  const point = points[index];
  const reading = `${point.date} · ${point.amount === null ? point.missing : formatWholeEuro(point.amount)}`;
  const choose = (clientX: number) => {
    if (!chart.current) return;
    const relative = clientX - chart.current.getBoundingClientRect().left - left;
    setSelected(Math.max(0, Math.min(last, Math.round(relative / span * last))));
  };
  return <div className="wb-plot">
    <div className="wb-row wb-caption">
      <span><i />{monthly ? "月度总收入" : "每日台账营业额"}</span>
      {selected !== null ? <output>{reading}</output> : <small>{monthly
        ? `${points[0].date} 至 ${point.date}`
        : `本月累计 ${amounts.length ? formatWholeEuro(data.income_summary.daily_ledger_revenue) : "—"} · 已统计 ${amounts.length} 天`}</small>}
    </div>
    <div ref={chart} className="wb-graph" role="slider" tabIndex={0}
      aria-label={monthly ? "查看每月总收入" : "查看每日台账营业额"}
      aria-valuemin={0} aria-valuemax={last} aria-valuenow={index} aria-valuetext={reading}
      onPointerMove={event => { if (event.pointerType === "mouse" || event.buttons) choose(event.clientX); }}
      onPointerDown={event => choose(event.clientX)}
      onPointerLeave={event => { if (event.pointerType === "mouse") setSelected(null); }}
      onBlur={() => setSelected(null)}
      onKeyDown={event => {
        if (event.key === "ArrowLeft") setSelected(Math.max(0, index - 1));
        else if (event.key === "ArrowRight") setSelected(Math.min(last, index + 1));
        else if (event.key === "Home") setSelected(0);
        else if (event.key === "End") setSelected(last);
        else if (event.key === "Escape") setSelected(null);
        else return;
        event.preventDefault();
      }}>
      <svg aria-hidden="true">
        {[0, 1, 2, 3, 4].map(n => <g key={n}>
          <line x1={left} x2={x(last) + (last ? 0 : span / 2)} y1={y(n * step)} y2={y(n * step)} stroke="#dce6f0" strokeDasharray={n ? "4 4" : undefined} />
          <text x={left - 9} y={y(n * step) + 4} textAnchor="end">{tick(n * step)}</text>
        </g>)}
        {indices.map(i => <text key={i} x={x(i)} y={height - 7} textAnchor="middle">{points[i].label}</text>)}
        <path d={path} stroke="currentColor" strokeWidth={2.4} fill="none" strokeLinejoin="round" />
        {selected !== null && <line x1={x(index)} x2={x(index)} y1={10} y2={bottom} stroke="currentColor" opacity=".4" strokeDasharray="3 3" />}
        {points.map(({ date, amount }, i) => amount != null &&
          <circle key={date} cx={x(i)} cy={y(amount)} r={i === selected ? 5 : monthly ? 3.8 : 2.6}
            stroke="currentColor" fill={i === selected ? "currentColor" : "white"} strokeWidth="1.8" />)}
      </svg>
      {!amounts.length && <span className="wb-no-data">暂无已统计收入</span>}
    </div>
  </div>;
}
