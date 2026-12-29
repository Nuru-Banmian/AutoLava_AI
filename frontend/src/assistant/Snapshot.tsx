import { ChevronLeft, ChevronRight, Table2 } from "lucide-react";
import { useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { formatWholeEuro } from "@/lib/user-api";
import type { Block } from "./types";

const seriesColors = ["#1165c4", "#087f73", "#ac5814", "#8751bc", "#b53a63"];
const numberFormat = new Intl.NumberFormat("de-DE", { maximumFractionDigits: 3 });
const tickFormat = new Intl.NumberFormat("zh-CN", { notation: "compact", maximumFractionDigits: 1 });

function valueText(cell: string | number | null, unit?: string | null) {
  if (cell == null) return "—";
  if (typeof cell === "string") return cell;
  if (unit === "€") return Number.isInteger(cell) ? formatWholeEuro(cell) : "€" + numberFormat.format(cell);
  return numberFormat.format(cell) + (unit || "");
}

function DataTable({ block }: { block: Block }) {
  const { columns, rows, statuses, unit } = block;
  const frame = useRef<HTMLDivElement>(null);
  const [wide, setWide] = useState(false);
  useEffect(() => {
    const node = frame.current;
    if (!node || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(() => setWide(node.scrollWidth > node.clientWidth));
    observer.observe(node);
    return () => observer.disconnect();
  }, []);
  return <>
    {wide && <p className="text-xs text-muted-foreground">左右滑动查看更多列</p>}
    <div ref={frame} className="max-h-80 overflow-auto rounded-lg border" role="region" tabIndex={0} aria-label={block.title}>
    <table className="w-full border-collapse text-left text-[13px]">
      <thead className="sticky top-0 z-10 bg-muted">
        <tr>{columns.map((name, i) => <th scope="col" className="bg-muted px-2 py-2 font-medium first:sticky first:left-0 sm:px-3" key={i}>
          <div className="w-max max-w-28">{name}</div>
        </th>)}
          {!!statuses?.length && <th scope="col" className="px-3 py-2 font-medium">状态</th>}
        </tr>
      </thead>
      <tbody>{rows.map((row, index) => <tr className="border-t bg-card even:bg-slate-50" key={index}>
        {row.map((cell, i) => <td className="bg-inherit px-2 py-2 align-top first:sticky first:left-0 sm:px-3" key={i}>
          <div className={i ? "w-max max-w-48" : "w-max max-w-28"}>{valueText(cell, i ? unit : null)}</div>
        </td>)}
        {!!statuses?.length && <td className="whitespace-nowrap px-3 py-2">{statuses[index] ?? "—"}</td>}
      </tr>)}</tbody>
    </table>
    </div>
  </>;
}

function tickSize(span: number) {
  const rough = span / 4;
  const scale = 10 ** Math.floor(Math.log10(rough));
  const step = [1, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10].find(n => n * scale >= rough) ?? 10;
  return Math.max(1, step * scale);
}

function axisLabel(value: string | number | null) {
  const text = String(value ?? "");
  const period = /^(\d{4}-\d{2})-(\d{2}) 至 (\d{4}-\d{2})-(\d{2})$/.exec(text);
  if (period) {
    const [, startMonth, startDay, endMonth, endDay] = period;
    if (startMonth === endMonth) {
      const [year, month] = startMonth.split("-").map(Number);
      if (startDay === "01" && Number(endDay) === new Date(Date.UTC(year, month, 0)).getUTCDate()) {
        return startMonth;
      }
      return startMonth.slice(5) + "/" + startDay + "–" + endDay;
    }
    return startMonth.slice(5) + "/" + startDay + "–" + endMonth.slice(5) + "/" + endDay;
  }
  if (/^\d{4}-\d{2}-\d{2}$/.test(text)) return text.slice(5);
  return text.length > 8 ? text.slice(0, 6) + "…" : text;
}

function SnapshotChart({ block }: { block: Block }) {
  const { rows, columns, unit, statuses, type } = block;
  const chart = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(480);
  const last = rows.length - 1;
  const [selected, setSelected] = useState(last);
  const index = Math.min(selected, last);
  const select = (value: number) => setSelected(Math.max(0, Math.min(last, value)));
  useEffect(() => {
    const element = chart.current;
    if (!element || typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(([entry]) => {
      if (entry.contentRect.width) setWidth(entry.contentRect.width);
    });
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const series = columns.slice(1).map((name, i) => ({
    name, color: seriesColors[i % seriesColors.length],
    values: rows.map(row => typeof row[i + 1] === "number" ? row[i + 1] as number : null),
  }));
  const numbers = series.flatMap(({ values }) => values.filter((n): n is number => n != null));
  const bottom = Math.min(0, ...numbers);
  const top = Math.max(0, ...numbers) || (bottom ? 0 : 1);
  const step = tickSize(top - bottom);
  const low = Math.floor(bottom / step);
  const high = Math.ceil(top / step);
  const ticks = Array.from({ length: high - low + 1 }, (_, i) => (low + i) * step);
  const left = Math.max(...ticks.map(n => tickFormat.format(n).length)) * 9 + 14;
  const span = Math.max(1, width - left - 14);
  const band = span / rows.length;
  const barWidth = Math.min(48, band * 0.72 / series.length);
  const x = (i: number) => left + band * (i + 0.5);
  const y = (n: number) => 158 - 146 * (n / step - low) / (high - low);
  const labels = Math.min(rows.length, Math.max(1, Math.floor(span / 75)));
  const detail = [rows[index][0], statuses?.[index]].filter(Boolean).join(" · ");
  const readings = series.map(({ name, values }) => name + " " + valueText(values[index], unit));
  const choose = (clientX: number) => {
    if (chart.current) select(Math.floor((clientX - chart.current.getBoundingClientRect().left - left) / band));
  };

  return <>
    <div className="relative h-48 touch-pan-y rounded-md focus-visible:outline-2 focus-visible:outline-ring"
      ref={chart} role="slider" tabIndex={0} aria-label={block.title}
      aria-valuemin={0} aria-valuemax={last} aria-valuenow={index}
      aria-valuetext={[detail, ...readings].join("，")}
      onPointerDown={event => choose(event.clientX)}
      onPointerMove={event => { if (event.pointerType === "mouse" || event.buttons) choose(event.clientX); }}
      onKeyDown={event => {
        if (event.key === "ArrowLeft" || event.key === "ArrowDown") select(index - 1);
        else if (event.key === "ArrowRight" || event.key === "ArrowUp") select(index + 1);
        else if (event.key === "Home") select(0);
        else if (event.key === "End") select(last);
        else return;
        event.preventDefault();
      }}>
      <svg aria-hidden="true" className="absolute inset-0 h-full w-full cursor-crosshair fill-muted-foreground text-[11px]">
        {ticks.map(n => <g key={n}>
          <line x1={left} x2={left + span} y1={y(n)} y2={y(n)} stroke="#d8e1ec" strokeDasharray={n ? "3 3" : undefined} />
          <text x={left - 7} y={y(n) + 4} textAnchor="end">{tickFormat.format(n)}</text>
        </g>)}
        {Array.from({ length: labels }, (_, i) => {
          const pos = Math.round(i * last / Math.max(1, labels - 1));
          const label = axisLabel(rows[pos][0]);
          const half = Math.max(24, label.length * 3.5);
          const center = Math.max(left + half, Math.min(width - half - 2, x(pos)));
          return <text key={pos} x={center} y={182} textAnchor="middle">{label}</text>;
        })}
        <line x1={x(index)} x2={x(index)} y1={8} y2={164} stroke="#657896" strokeDasharray="3 3" />
        {series.map(({ values, color }, s) => <g key={s}>
          {type === "line" && <path fill="none" stroke={color} strokeWidth={2}
            d={values.map((n, i) => n == null ? "" : (values[i - 1] == null ? "M" : "L") + x(i) + "," + y(n)).join(" ")} />}
          {values.map((n, i) => n == null ? null : type === "line"
            ? <circle key={i} cx={x(i)} cy={y(n)} r={index === i ? 4 : Math.min(2.8, band / 3)}
              stroke={color} strokeWidth="1.6" fill={index === i ? color : "white"} />
            : <rect key={i} x={x(i) + barWidth * (s - series.length / 2)}
              y={Math.min(y(n), y(0))} height={Math.max(1, Math.abs(y(n) - y(0)))} rx={2}
              width={barWidth * 0.94} fill={color} opacity={index === i ? 1 : 0.76} />)}
        </g>)}
      </svg>
    </div>
    <div className="flex items-center gap-1 rounded-lg bg-muted/70">
      <Button size="icon" variant="ghost" aria-label="上一个数据点" disabled={index === 0} onClick={() => select(index - 1)}><ChevronLeft /></Button>
      <div aria-live="polite" className="min-w-0 flex-1 py-2 text-center text-[13px]">
        <b className="font-medium">{detail}</b>
        <div className="mt-0.5 flex flex-wrap justify-center gap-x-3 text-xs">
          {readings.map((reading, i) => <span key={i} style={{ color: series[i].color }}>{reading}</span>)}
        </div>
      </div>
      <Button size="icon" variant="ghost" aria-label="下一个数据点" disabled={index === last} onClick={() => select(index + 1)}><ChevronRight /></Button>
    </div>
  </>;
}

export function Snapshot({ block }: { block: Block }) {
  const [table, setTable] = useState(false);
  const chart = block.type !== "table" && block.columns.length > 1 && block.rows.length > 0;
  return <figure className="grid min-w-0 gap-2 rounded-xl border bg-card p-3 sm:p-4">
    <figcaption className="flex min-w-0 flex-wrap items-center justify-between gap-x-2">
      <b className="font-semibold">{block.title}{block.unit && <span className="ml-2 text-xs font-normal text-muted-foreground">单位 {block.unit}</span>}</b>
      {chart && <Button className="min-h-9 px-2 text-xs text-primary" variant="ghost" aria-label={table ? "查看图表" : "查看表格"} onClick={() => setTable(!table)}>
        <Table2 aria-hidden /><span className="hidden min-[360px]:inline">{table ? "查看图表" : "查看表格"}</span>
      </Button>}
    </figcaption>
    {chart && !table ? <SnapshotChart block={block} /> : <DataTable block={block} />}
    {block.note && <details className="scroll-my-3 text-xs leading-relaxed text-muted-foreground" onToggle={({ currentTarget }) => {
      if (currentTarget.open) currentTarget.scrollIntoView({ block: "nearest" });
    }}>
      <summary className="w-fit cursor-pointer py-1 hover:text-primary">统计说明</summary>
      <p>{block.note}</p>
    </details>}
  </figure>;
}
