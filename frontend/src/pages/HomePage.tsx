import { useQuery, useQueryClient } from "@tanstack/react-query";
import { addDays, format, parseISO } from "date-fns";
import { ArrowRight, Cloud, CloudRain, PencilLine, RefreshCw, Sun } from "lucide-react";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";

import { api, friendlyApiError } from "@/api/client";
import type { AccessibleStore, ChartsResponse, WeatherResponse } from "@/api/types";
import { currentSessionScope } from "@/auth/sessionScope";
import { useHomeReminders } from "@/components/home/HomeReminders";
import { HomeTrend } from "@/components/home/HomeTrend";
import { analysisRange } from "@/lib/business-record-ranges";
import { chartsKey, dashboardKey, formatWholeEuro, ledgerRecordKey, loadLedgerRecord, storeLocalToday } from "@/lib/user-api";
import { AskAssistant, useAssistantReturn } from "@/navigation/assistant";
import { useStore } from "@/stores/StoreProvider";
import "./HomePage.css";

function useLedger(storeId: number, date: string) {
  return useQuery({
    queryKey: ledgerRecordKey(storeId, date),
    queryFn: ({ signal }) => loadLedgerRecord(storeId, date, signal),
    refetchInterval: 60_000,
  });
}

function useIncome(storeId: number, today: string, halfYear: boolean, enabled = true) {
  const { start, end, bucket } = analysisRange(halfYear ? "six-months" : "current-month", today);
  const search = new URLSearchParams({ start, end, bucket }).toString();
  return useQuery({
    queryKey: chartsKey(storeId, search), enabled, refetchInterval: 60_000,
    queryFn: ({ signal }) => api<ChartsResponse>(`/charts/${storeId}?${search}`, { signal }),
  });
}

function Forecast({ storeId, tomorrow }: { storeId: number; tomorrow: string }) {
  const { data, error, isPending, refetch } = useQuery({
    queryKey: [...dashboardKey(storeId), "forecast", tomorrow],
    queryFn: ({ signal }) => api<WeatherResponse>(`/weather/${storeId}/${tomorrow}`, { signal }),
    retry: 1,
  });
  const Icon = data?.weather === "晴" ? Sun : data?.weather?.includes("雨") ? CloudRain : Cloud;
  const details = [];
  if (data?.temperature_min != null && data.temperature_max != null) {
    details.push(`${data.temperature_min}–${data.temperature_max} °C`);
  }
  if (data?.precipitation != null) details.push(`降水 ${data.precipitation} mm`);
  return <section>
    <h2>明日天气</h2>
    {isPending ? <p>查询天气中…</p> : <>
      <strong><Icon size={24} />{data?.weather || "暂无预报"}</strong>
      {details.length > 0 && <small>{details.join(" · ")}</small>}
      {error && <p className="wb-error" role="alert">{data ? "预报刷新失败" : "天气暂不可用"} <button onClick={() => void refetch()}>重试</button></p>}
    </>}
  </section>;
}

function Workbench({ store, today }: { store: AccessibleStore; today: string }) {
  const client = useQueryClient();
  const active = store.is_active !== false;
  const yesterday = format(addDays(parseISO(today), -1), "yyyy-MM-dd");
  const tomorrow = format(addDays(parseISO(today), 1), "yyyy-MM-dd");
  const record = useLedger(store.id, today);
  const prior = useLedger(store.id, yesterday);
  const restored = useAssistantReturn(store.id);
  const [monthly, setMonthly] = useState(restored.monthly);
  const [refreshing, setRefreshing] = useState(false);
  const month = useIncome(store.id, today, false);
  const six = useIncome(store.id, today, true, monthly);
  const trend = monthly ? six : month;
  const { overlay, panel } = useHomeReminders(store.id, today, active, store.company_settlement_enabled);
  const summary = month.data?.income_summary;
  const hasLedger = month.data?.daily.some(day => day.revenue != null);
  const hasIncome = !!summary && (hasLedger || summary.confirmed_settlement_income > 0);
  const refresh = async () => {
    setRefreshing(true);
    try {
      await Promise.all([
        client.invalidateQueries({ queryKey: dashboardKey(store.id) }),
        client.invalidateQueries({ queryKey: ["settlement-month", currentSessionScope(), store.id], type: "active" }),
        record.refetch(), prior.refetch(), month.refetch(), ...(monthly ? [six.refetch()] : []),
      ]);
    } finally {
      setRefreshing(false);
    }
  };
  const weekday = new Intl.DateTimeFormat("zh-CN", { weekday: "long" });
  return <section className="wb" aria-label="记账工作台">
    <header className="wb-row wb-header">
      <div><h1>记账工作台</h1><time dateTime={today}>{today} · {weekday.format(parseISO(today))}</time></div>
      <div>
        <AskAssistant origin="home" storeId={store.id} monthly={monthly}
          range={analysisRange(monthly ? "six-months" : "current-month", today)} />
        <button onClick={() => void refresh()} disabled={refreshing} aria-label="刷新工作台" title="刷新工作台">
        <RefreshCw size={16} className={refreshing ? "animate-spin" : ""} />
      </button></div>
    </header>
    {overlay}
    {!active && <p role="status">该门店已归档，仅可查看历史数据和经营分析。</p>}
    <div className="wb-box wb-hero">
      <section aria-label="今日状态">
        <div className="wb-today"><h2>今日台账</h2>
          {record.data !== undefined && <span className={record.data ? "saved" : ""}>{record.data?.is_open ?? "未录入"}</span>}
        </div>
        {record.isPending ? <p role="status">加载今日状态…</p> : record.data !== undefined &&
          <strong>{record.data ? record.data.daily_revenue == null ? "今日未统计" : formatWholeEuro(record.data.daily_revenue) : "今天还没记账"}</strong>}
        {record.error && <p role="alert" className="wb-error">{record.data === undefined ? "暂时无法确认是否已记录。" : "刷新失败，显示上次结果。"}
          <button disabled={record.isFetching} onClick={() => void record.refetch()}>重试今日状态</button></p>}
        {active ? <Link className="wb-primary" to={`/ledger?date=${today}`}><PencilLine size={16} />
          {record.data ? "修改今日台账" : record.data === null ? "立即记账" : "进入记账"}
        </Link> : record.data && <Link className="wb-link" to={`/database?date=${today}`}>查看今日台账</Link>}
      </section>
      <section>
        <h2>昨日营业额</h2>
        {prior.isPending ? <p role="status">加载中…</p> : prior.data !== undefined && <>
          <strong>{prior.data ? prior.data.daily_revenue === null ? "未统计" : formatWholeEuro(prior.data.daily_revenue) : "未录入"}</strong>
          <small>{weekday.format(parseISO(yesterday))}{prior.data && ` · ${prior.data.is_open}`}
            {store.wash_count_enabled && prior.data?.wash_count != null && <> · <span className="whitespace-nowrap">洗车 {prior.data.wash_count} 辆</span></>}
            {active && prior.data === null && <> · <Link className="wb-link" to={`/ledger?date=${yesterday}`}>补记昨日</Link></>}
          </small>
        </>}
        {prior.error && <p role="alert" className="wb-error">{prior.data !== undefined ? "刷新失败，显示上次结果。" : "昨日加载失败。"}
          <button onClick={() => void prior.refetch()}>重试</button></p>}
      </section>
      <Forecast storeId={store.id} tomorrow={tomorrow} />
    </div>
    <div className={`wb-middle${panel ? " has-tasks" : ""}`}>
      <div className="wb-performance">
        <section className="wb-box wb-summary" aria-label="本月收入">
          {month.isPending && <p role="status">本月收入加载中…</p>}
          {summary && <>
            <div>本月总收入 <b>{hasIncome ? formatWholeEuro(summary.total_income) : "—"}</b></div>
            <div>日常营业额 <b>{formatWholeEuro(hasLedger ? summary.daily_ledger_revenue : null)}</b></div>
            {(store.company_settlement_enabled || summary.confirmed_settlement_income > 0) &&
              <div>已确认公司结算 <b>{formatWholeEuro(summary.confirmed_settlement_income)}</b></div>}
          </>}
          {month.error && <p className="wb-error" role="alert">{friendlyApiError(month.error, summary ? "本月收入刷新失败，显示上次结果。" : "本月收入加载失败。")}<button onClick={() => void month.refetch()}>重试</button></p>}
          <Link to="/analysis" className="wb-link">经营分析 <ArrowRight size={16} /></Link>
        </section>
        <section className="wb-box wb-trend" aria-label="首页趋势">
          <div className="wb-row">
            <h2>{monthly ? "月度总收入趋势" : "营业额趋势"}</h2>
            <div className="wb-switch" role="group" aria-label="趋势区间">
              <button aria-pressed={!monthly} onClick={() => setMonthly(false)}>本月</button>
              <button aria-pressed={monthly} onClick={() => setMonthly(true)}>近半年</button>
            </div>
          </div>
          {trend.isPending && <p role="status">正在加载趋势…</p>}
          {trend.error && <p className="wb-error" role="alert">{trend.data ? "趋势刷新失败，显示上次结果。" : "趋势加载失败。"}<button onClick={() => void trend.refetch()}>重试</button></p>}
          {trend.data && <HomeTrend key={monthly ? "months" : "days"} data={trend.data} monthly={monthly} today={today} />}
        </section>
      </div>
      {panel}
    </div>
  </section>;
}

export function HomePage() {
  const { selected, isLoading } = useStore();
  const [, setClock] = useState(Date.now);
  useEffect(() => {
    const tick = () => setClock(Date.now());
    const timer = window.setInterval(tick, 30_000);
    document.addEventListener("visibilitychange", tick);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", tick);
    };
  }, []);
  if (!selected) return <section><h1 className="text-2xl font-semibold">首页</h1><p role="status">{isLoading ? "正在加载门店…" : "请先选择门店。"}</p></section>;
  const today = storeLocalToday(selected);
  return <Workbench key={`${selected.id}:${today}:${selected.is_active}`} store={selected} today={today} />;
}
