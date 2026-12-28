import { useMutation } from "@tanstack/react-query";
import { isMatch } from "date-fns";
import { useEffect } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";

import { friendlyApiError } from "@/api/client";
import { BusinessAnalysisCard } from "@/components/BusinessAnalysisCard";
import { RecordFilters } from "@/components/RecordFilters";
import { downloadBusinessRecords } from "@/lib/business-record-export";
import { monthRange, type DateRange, type RecordRangeMode } from "@/lib/business-record-ranges";
import { storeLocalToday } from "@/lib/user-api";
import type { BusinessRecordsViewState } from "@/navigation/business-records-return";
import { useStore } from "@/stores/StoreProvider";

export function AnalysisPage() {
  const { selected } = useStore();
  return selected
    ? <Analysis key={selected.id} storeId={selected.id} today={storeLocalToday(selected)} />
    : <p role="status">请先选择门店。</p>;
}

function Analysis({ storeId, today }: { storeId: number; today: string }) {
  useEffect(() => { window.scrollTo({ top: 0 }); }, []);
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  const start = params.get("start") ?? "";
  const end = params.get("end") ?? "";
  const valid = params.get("store") === String(storeId)
    && isMatch(start, "yyyy-MM-dd") && isMatch(end, "yyyy-MM-dd") && start <= end && start <= today;
  const mode = valid && params.get("mode") === "custom" && end <= today ? "custom" : "month";
  const range = mode === "custom" ? { start, end } : monthRange((valid ? start : today).slice(0, 7));
  const exportRecords = useMutation({
    mutationFn: (dates: DateRange) => downloadBusinessRecords(storeId, dates),
  });

  function search(recordMode: RecordRangeMode, dates: DateRange) {
    return new URLSearchParams({ store: String(storeId), mode: recordMode, ...dates });
  }

  function openRecord(date: string) {
    const restoreBusinessRecords: BusinessRecordsViewState = {
      storeId, recordMode: mode, range, page: 1, selectedDate: date,
      mobileRecordDate: date, scrollY: 0, analysisSearch: "?" + search(mode, range),
    };
    navigate(`/database?date=${date}`, { state: { restoreBusinessRecords } });
  }

  return <section aria-label="详细经营分析" className="grid min-w-0 gap-3">
    <Link className="w-fit text-sm text-primary" to="/">← 返回记账工作台</Link>
    <RecordFilters mode={mode} range={range} today={today}
      onChange={(next, dates) => {
        exportRecords.reset();
        setParams(search(next, dates), { replace: true });
      }}
      onExport={() => exportRecords.mutate(range)}
      exporting={exportRecords.isPending}
      exportError={exportRecords.error ? friendlyApiError(exportRecords.error, "导出失败，请重试") : ""}
    />
    <BusinessAnalysisCard storeId={storeId} range={range} today={today} onSelectDate={openRecord} />
  </section>;
}
